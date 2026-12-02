"""Claim generator (thesis contribution, chunk 2): task spec -> topology-aware ResourceClaim.

Three steps, each inspectable:
  1. task class -> what the task is sensitive to          (PROFILE: the knowledge base)
  2. needs -> constraints the cluster can actually enforce (Caps: discovered from DeviceClasses + ResourceSlices)
  3. emit the claim: one alternative for locality=required, a firstAvailable ladder for locality=preferred

Rules agreed in the design review (2026-11-04):
  - class is explicit (no inference from free text here)
  - the generator never changes the GPU count, only how close the devices are
  - a ladder step whose attribute no driver publishes is dropped, with the reason in the report

Everything the claim generator does lives in this file (the capability sources and the `gen` command were moved here
from topo.py; topo.py keeps the same names as aliases):

  python3 claimgen.py tasks/train-4gpu.yaml [--offline]     (same output as `python3 topo.py gen ...`)
"""
import argparse
import json
import math
import re

import yaml

PCIE = "resource.kubernetes.io/pcieRoot"
# Planned for the driver patch: ONE shared attribute domain for all drivers. matchAttribute needs the exact same
# qualified name on every device, so a per-driver domain (gpu-n1.example.com/...) could never match across nodes.
NVLINK = "topology.lab.example.com/nvlinkDomain"

CLASSES = ("training", "io_heavy", "inference", "generic")
# Locality ladder per class, best first. "node" = no constraint (a claim's devices always share one node).
PROFILE = {
    "training": {"sensitive_to": "GPU-to-GPU bandwidth", "ladder": ["nvlink", "root", "node"]},
    "io_heavy": {"sensitive_to": "GPU-to-NIC/storage path", "ladder": ["root", "node"]},
    "inference": {"sensitive_to": "wasted GPU memory", "forms": ["partition", "share", "whole"]},
    "generic": {"sensitive_to": "nothing", "ladder": ["node"]},
}
STEP_ATTR = {"nvlink": NVLINK, "root": PCIE}
# Device kinds are the cluster's DeviceClasses (this is how a real cluster names its device types).
KIND_CLASS = {"gpu": "topo-gpu", "nic": "topo-nic", "part": "topo-part", "share": "topo-share"}


def qgi(v):
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(Ti|Gi|Mi|Ki)?", str(v))
    if not m:
        return None
    return float(m.group(1)) * {None: 1 / 2**30, "Ki": 1 / 2**20, "Mi": 1 / 1024, "Gi": 1, "Ti": 1024}[m.group(2)]


class Caps:
    """What the cluster can express. drivers: kind -> [driver]; attrs: driver -> {qualified attribute};
    mem: driver -> {device memory Gi}; compute: driver -> device compute (whole-device value)."""

    def __init__(self, deviceclasses, slices):
        self.drivers = {k: [] for k in KIND_CLASS}
        for dc in deviceclasses:
            kind = next((k for k, c in KIND_CLASS.items() if c == dc["metadata"]["name"]), None)
            if kind:
                expr = " ".join(s.get("cel", {}).get("expression", "") for s in dc["spec"].get("selectors", []))
                self.drivers[kind] = re.findall(r"'([^']+)'", expr)
        self.attrs, self.mem, self.compute = {}, {}, {}
        for s in slices:
            sp = s["spec"]
            drv = sp["driver"]
            for d in sp.get("devices") or []:
                for a in d.get("attributes") or {}:
                    self.attrs.setdefault(drv, set()).add(a if "/" in a else f"{drv}/{a}")
                cap = d.get("capacity") or {}
                if "memory" in cap:
                    self.mem.setdefault(drv, set()).add(qgi(cap["memory"]["value"]))
                if "compute" in cap:
                    self.compute[drv] = max(self.compute.get(drv, 0), float(cap["compute"]["value"]))

    def publishes(self, kind, attr):
        return [d for d in self.drivers[kind] if attr in self.attrs.get(d, ())]

    def summary(self):
        """Comparable view (used to check offline discovery == live discovery)."""
        return {"drivers": {k: sorted(v) for k, v in self.drivers.items()},
                "pcieRoot": sorted(d for d, a in self.attrs.items() if PCIE in a),
                "mem": {d: sorted(m) for d, m in sorted(self.mem.items())}}


def normalize(task):
    t = dict(task)
    if t.get("class") not in CLASSES:
        raise ValueError(f"task.class must be one of {CLASSES}, got {t.get('class')!r}")
    t.setdefault("gpus", 1)
    t.setdefault("needs_nic", False)
    t.setdefault("locality", "preferred")
    if t["locality"] not in ("required", "preferred"):
        raise ValueError("task.locality must be required or preferred")
    if t["class"] == "inference":
        if t["gpus"] != 1:
            raise ValueError("inference tasks are single-GPU here; use class training or generic for more")
        if not t.get("gpu_memory_gi"):
            raise ValueError("inference tasks need gpu_memory_gi")
    return t


def or_chain(drivers, cond):
    """Per-driver CEL: capacity/attribute domains are driver-specific, so guard each term by device.driver."""
    return " || ".join(f'(device.driver == "{d}" && {cond(d)})' for d in drivers) or "false"


def mem_cel(drivers, lo=None, hi=None):
    def cond(d):
        parts = []
        if lo is not None:
            parts.append(f'device.capacity["{d}"].memory.compareTo(quantity("{lo:g}Gi")) >= 0')
        if hi is not None:
            parts.append(f'device.capacity["{d}"].memory.compareTo(quantity("{hi:g}Gi")) <= 0')
        return " && ".join(parts)
    return or_chain(drivers, cond)


def nic_request(t):
    ex = {"deviceClassName": KIND_CLASS["nic"], "count": 1}
    bw = t.get("nic_bandwidth_g")
    if bw:
        ex["capacity"] = {"requests": {"ingressBandwidth": f"{bw['in']}G", "egressBandwidth": f"{bw['out']}G"}}
    return {"name": "nic", "exactly": ex}


def pack(main, alts, required):
    """alts: [(name, body)] best first. One alternative -> exactly; several -> firstAvailable ladder."""
    if required or len(alts) == 1:
        return {"name": main, "exactly": alts[0][1]}, [alts[0][0]]
    return {"name": main, "firstAvailable": [dict(name=n, **b) for n, b in alts]}, [n for n, _ in alts]


def compile_task(task, caps):
    """-> (spec.devices dict, report dict)."""
    t = normalize(task)
    rep = {"class": t["class"], "sensitive_to": PROFILE[t["class"]]["sensitive_to"], "locality": t["locality"],
           "alternatives": [], "dropped": [], "warnings": []}
    if t["class"] == "inference":
        return compile_inference(t, caps, rep)

    gpu_drv = caps.drivers["gpu"]
    if not gpu_drv:
        raise ValueError("cluster publishes no whole-GPU DeviceClass (topo-gpu)")
    floor = mem_cel(gpu_drv, lo=t["min_memory_gi"]) if t.get("min_memory_gi") else None
    body = {"deviceClassName": KIND_CLASS["gpu"], "count": t["gpus"]}
    if floor:
        body["selectors"] = [{"cel": {"expression": floor}}]

    steps = []
    for st in PROFILE[t["class"]]["ladder"]:
        if st == "node":
            steps.append(st)
            continue
        attr = STEP_ATTR[st]
        if not caps.publishes("gpu", attr):
            rep["dropped"].append({"step": st, "reason": f"no GPU driver publishes {attr}"})
            continue
        if st == "root" and t["needs_nic"] and not caps.publishes("nic", attr):
            rep["dropped"].append({"step": st, "reason": f"no NIC driver publishes {attr}"})
            continue
        steps.append(st)
    if t["locality"] == "required":
        steps = steps[:1]
        if steps == ["node"] and t["class"] != "generic":
            rep["warnings"].append("locality=required but no locality attribute is published: claim is unconstrained")

    req, rep["alternatives"] = pack("gpus", [(s, dict(body)) for s in steps], t["locality"] == "required")
    reqs = [req]
    if t["needs_nic"]:
        reqs.append(nic_request(t))
    cons = []
    single = "exactly" in req
    for st in steps:
        if st == "node":
            continue
        ref = "gpus" if single else f"gpus/{st}"
        members = [ref] + (["nic"] if st == "root" and t["needs_nic"] else [])
        cons.append({"requests": members, "matchAttribute": STEP_ATTR[st]})
    out = {"requests": reqs}
    if cons:
        out["constraints"] = cons
    return out, rep


def compile_inference(t, caps, rep):
    m = float(t["gpu_memory_gi"])
    alts = []
    # partition: smallest published slice >= need. Each driver's largest size is its whole GPU ("full" device), not a slice.
    sizes = {d: {s for s in caps.mem.get(d, ()) if s < max(caps.mem.get(d, {0}))} for d in caps.drivers["part"]}
    fits = [s for ss in sizes.values() for s in ss if s >= m]
    if fits:
        best = min(fits)
        drv = [d for d, ss in sizes.items() if best in ss]
        alts.append(("partition", {"deviceClassName": KIND_CLASS["part"], "count": 1,
                                   "selectors": [{"cel": {"expression": mem_cel(drv, lo=m, hi=best)}}]}))
    else:
        rep["dropped"].append({"step": "partition", "reason": f"no partition >= {m:g}Gi is published"})
    share = [d for d in caps.drivers["share"] if max(caps.mem.get(d, {0})) >= m]
    if share:
        d0 = share[0]
        comp = math.ceil(m * caps.compute.get(d0, 100) / max(caps.mem[d0]))   # compute in proportion to memory
        alts.append(("share", {"deviceClassName": KIND_CLASS["share"], "count": 1,
                               "selectors": [{"cel": {"expression": or_chain(share, lambda d: "true")}}],
                               "capacity": {"requests": {"memory": f"{m:g}Gi", "compute": str(comp)}}}))
    else:
        rep["dropped"].append({"step": "share", "reason": f"no shareable GPU with >= {m:g}Gi"})
    if caps.drivers["gpu"]:
        alts.append(("whole", {"deviceClassName": KIND_CLASS["gpu"], "count": 1,
                               "selectors": [{"cel": {"expression": mem_cel(caps.drivers["gpu"], lo=m)}}]}))
    if not alts:
        raise ValueError(f"no device form can hold {m:g}Gi")
    req, rep["alternatives"] = pack("gpu", alts, t["locality"] == "required")
    return {"requests": [req]}, rep


# ================================================================================================================
# Capability sources and the generator command (moved from topo.py; topo.py keeps the same names as aliases).
# They use the lab's driver facts and cluster helpers from topo.py, imported only when called (topo imports this
# module, so a top-level import would be circular).
# ================================================================================================================
def synthetic_slices(topo_nodes):
    """ResourceSlices the driver SHOULD publish for topology.yaml (same shape as live ones), for offline generation."""
    import topo
    out = []
    for n in topo_nodes.values():
        devs = []
        for dev, root, mem, _ in n.gpus():
            devs.append({"name": dev, "attributes": {"index": {"int": int(dev.split("-")[1])}, "model": {"string": topo.GPU_MODEL},
                                                     topo.PCIE: {"string": root}},
                         "capacity": {"memory": {"value": f"{mem}Gi"},
                                      "compute": {"value": str(topo.GPU_COMPUTE * mem // topo.GPU_MEM_GI)}}})
        out.append({"spec": {"driver": n.gpu_driver, "devices": devs}})
        if n.n_nic:
            out.append({"spec": {"driver": n.nic_driver, "devices": [
                {"name": dev, "attributes": {topo.PCIE: {"string": root}},
                 "capacity": {"ingressBandwidth": {"value": f"{topo.NIC_GBPS}G"},
                              "egressBandwidth": {"value": f"{topo.NIC_GBPS}G"}}}
                for dev, root in n.nics()]}})
    return out


def caps_offline(topo_nodes):
    """Capabilities derived from topology.yaml (the DeviceClasses topo.py creates + the slices the driver should publish)."""
    import topo
    return Caps(topo.device_classes(topo_nodes), synthetic_slices(topo_nodes))


def caps_live():
    """Capabilities read from the running cluster (DeviceClasses + ResourceSlices)."""
    import topo
    return Caps(topo.kjson("get", "deviceclasses")["items"], topo.kjson("get", "resourceslices")["items"])


def load_task(path):
    """A task spec file: either {task: {...}} or the spec itself."""
    raw = yaml.safe_load(open(path))
    return raw.get("task", raw)


def generate(task, caps):
    """Task spec -> (ResourceClaim manifest, report)."""
    import topo
    devices, rep = compile_task(task, caps)
    name = re.sub(r"[^a-z0-9-]", "-", str(task.get("name", "generated")).lower())
    return topo.claim_obj(name, devices["requests"], devices.get("constraints")), rep


def print_generated(task_path, offline=False):
    """The `gen` command: live discovery by default; offline derives the capabilities from topology.yaml."""
    import topo
    task = load_task(task_path)
    caps = caps_offline(topo.load_topology()) if offline else caps_live()
    claim, rep = generate(task, caps)
    print("# claimgen report: " + json.dumps(rep, sort_keys=True))
    print(yaml.safe_dump(claim, sort_keys=False))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Claim generator: task spec -> topology-aware DRA ResourceClaim")
    ap.add_argument("task", help="task spec YAML (e.g. tasks/train-4gpu.yaml)")
    ap.add_argument("--offline", action="store_true", help="derive capabilities from topology.yaml instead of the cluster")
    a = ap.parse_args(argv)
    print_generated(a.task, a.offline)


if __name__ == "__main__":
    main()
