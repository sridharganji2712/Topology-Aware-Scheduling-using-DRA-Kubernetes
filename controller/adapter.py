"""Adapter: live Kubernetes objects -> the exact inputs the simulator's decision functions already take.

No decision logic lives here. Given a snapshot (pods, claims, ResourceSlices, DeviceClasses, DeviceTaintRules, now),
it builds:
  scoring_inventory   scoring.inventory.Inventory (GPUs/NICs of the plain nodes + GPUs in use)  -> strictness, scorer
  explain_inventory   explain.Inventory (every device, classes, taint rules, allocations)        -> reasons (H2)
  caps                claimgen.Caps (device kinds + published attributes)                        -> claim generator
  task / job          task spec from the pod's annotations; the strictness job dict (tiers, est, c, q_ref, arrived)
  running             [(estimated end time, Placement)] of the controller's running pods
These mirror topo.inventory_live() and explain.live_inventory(), but work on JSON the controller fetched (or a test
fixture), so they can be tested offline.
"""
import datetime

import claimgen
import explain
from scoring.inventory import Gpu, Inventory, Nic, Placement
from strictness import C_BY_CLASS, POLICIES, estimate
from strictness.common import make_tiers, ref_quality

from .mutate import ANN, CLAIM_REF

PCIE = claimgen.PCIE
WHOLE_GPU_CLASSES = ("training", "io_heavy", "generic")        # strictness tiers apply (scoring inventory models these)


def ts(s):
    """RFC 3339 timestamp -> epoch seconds."""
    return datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def node_maps(topo_nodes):
    gpu = {n.gpu_driver: n.id for n in topo_nodes.values() if n.mode == "plain"}
    nic = {n.nic_driver: n.id for n in topo_nodes.values() if n.mode == "plain" and n.n_nic}
    return gpu, nic


# ------------------------------------------------------------------------------------------------ inventories
def scoring_inventory(snap, topo_nodes):
    gpu_node, nic_node = node_maps(topo_nodes)
    gpus, nics = [], []
    for s in snap["slices"]:
        drv = s["spec"]["driver"]
        for dev in s["spec"].get("devices") or []:
            a = dev.get("attributes") or {}
            root = a.get(PCIE, {}).get("string")
            if drv in gpu_node:
                gpus.append(Gpu(gpu_node[drv], dev["name"], root, a["index"]["int"], drv, a.get("uuid", {}).get("string", "")))
            elif drv in nic_node:
                nics.append(Nic(nic_node[drv], dev["name"], root, drv))
    used = set()
    for c in snap["claims"]:
        for r in ((c.get("status") or {}).get("allocation") or {}).get("devices", {}).get("results", []):
            if r["driver"] in gpu_node and not r.get("adminAccess"):
                used.add((gpu_node[r["driver"]], r["device"]))
    return Inventory(gpus, nics, used)


def explain_inventory(snap, topo_nodes):
    node_of = {}
    for n in topo_nodes.values():
        node_of[n.gpu_driver] = n.id
        node_of[n.nic_driver] = n.id
    devs, counters = explain.parse_slices(snap["slices"], node_of)
    classes = {dc["metadata"]["name"]: [s["cel"]["expression"] for s in dc["spec"].get("selectors", []) if "cel" in s]
               for dc in snap["classes"]}
    inv = explain.Inventory(devs, classes, counters, list(topo_nodes), snap.get("rules", []))
    for c in snap["claims"]:
        for r in ((c.get("status") or {}).get("allocation") or {}).get("devices", {}).get("results", []):
            d = inv.by_key.get((r["driver"], r["device"]))
            if d is not None:
                inv.allocs.append({"driver": r["driver"], "device": r["device"], "admin": bool(r.get("adminAccess")),
                                   "consumed": {k: explain.qty(v) for k, v in (r.get("consumedCapacity") or {}).items()},
                                   "node": d.node})
    return inv


def caps(snap):
    return claimgen.Caps(snap["classes"], snap["slices"])


# ------------------------------------------------------------------------------------------------ pods
def managed(pod, cfg):
    """Opted in AND admitted (has our claim reference)."""
    meta = pod["metadata"]
    return (meta.get("namespace") == cfg["namespace"] and ANN["class"] in (meta.get("annotations") or {})
            and any(r.get("name") == CLAIM_REF for r in pod["spec"].get("resourceClaims") or []))


def gated(pod, cfg):
    return any(g["name"] == cfg["gate"] for g in pod["spec"].get("schedulingGates") or [])


def task_of(pod, cfg):
    """Task spec from the annotations. Raises ValueError with a readable message on bad values."""
    a = pod["metadata"].get("annotations") or {}
    cls = a.get(ANN["class"])
    if cls not in claimgen.CLASSES:
        raise ValueError(f"{ANN['class']} must be one of {', '.join(claimgen.CLASSES)}, not {cls!r}")
    try:
        gpus = int(a.get(ANN["gpus"], "1"))
    except ValueError:
        raise ValueError(f"{ANN['gpus']} must be an integer, not {a.get(ANN['gpus'])!r}")
    if gpus < 1:
        raise ValueError(f"{ANN['gpus']} must be >= 1")
    nic = str(a.get(ANN["nic"], "false")).lower()
    if nic not in ("true", "false"):
        raise ValueError(f"{ANN['nic']} must be true or false")
    loc = a.get(ANN["locality"], "preferred")
    if loc not in ("required", "preferred"):
        raise ValueError(f"{ANN['locality']} must be required or preferred")
    pol = a.get(ANN["policy"], cfg["policy"])
    if pol not in POLICIES:
        raise ValueError(f"{ANN['policy']} must be one of {', '.join(POLICIES)}, not {pol!r}")
    task = {"name": pod["metadata"]["name"], "class": cls, "gpus": gpus, "needs_nic": nic == "true",
            "locality": loc, "policy": pol}
    if cls == "inference":
        task["gpu_memory_gi"] = float(a.get(PREFIX_MEM, "16"))
    return task


PREFIX_MEM = "topo.lab/gpu-memory-gi"


def estimate_of(pod, task, cfg, history):
    """Runtime estimate in seconds: topo.lab/runtime -> history median -> class default (controller config)."""
    a = pod["metadata"].get("annotations") or {}
    img = pod["spec"]["containers"][0].get("image")
    job = {"annotations": {estimate.ANNOTATION: a[ANN["runtime"]]} if ANN["runtime"] in a else {},
           "namespace": pod["metadata"]["namespace"], "image": img, "gpus": task["gpus"], "cls": task["class"]}
    est, src = estimate.estimate_new(job, history)
    if src == "class_default":
        est = float(cfg["runtime_defaults"].get(task["class"], cfg["runtime_defaults"]["generic"]))
    return est, src


def job_of(pod, task, est, inv0):
    """The strictness job dict, built exactly as simulate.enrich() builds it."""
    j = {"id": pod["metadata"]["name"], "gpus": task["gpus"], "needs_nic": task["needs_nic"],
         "locality": task["locality"], "cls": task["class"], "est": est, "base": est,
         "c": C_BY_CLASS[task["class"]], "arrived": ts(pod["metadata"]["creationTimestamp"])}
    j["tiers"] = make_tiers(task["gpus"], task["needs_nic"], task["locality"], inv0)
    j["q_ref"] = ref_quality(j, inv0)
    return j


def claim_of(pod, snap, cfg):
    name = pod["metadata"]["name"] + cfg["claim_suffix"]
    return next((c for c in snap["claims"] if c["metadata"]["name"] == name
                 and c["metadata"].get("namespace") == pod["metadata"]["namespace"]), None)


def placement_of(claim, inv, topo_nodes):
    """Allocated devices of a claim as a scoring Placement (None if not allocated / not on a plain node)."""
    gpu_node, nic_node = node_maps(topo_nodes)
    res = ((claim.get("status") or {}).get("allocation") or {}).get("devices", {}).get("results", [])
    gpus = [g for r in res if r["driver"] in gpu_node for g in inv.gpus
            if g.node == gpu_node[r["driver"]] and g.name == r["device"]]
    nic = next((n for r in res if r["driver"] in nic_node for n in inv.nics
                if n.node == nic_node[r["driver"]] and n.name == r["device"]), None)
    if not gpus:
        return None
    return Placement(gpus[0].node, gpus, nic)


def start_of(pod):
    """When the pod's work started: status.startTime, else the controller's released-at annotation."""
    st = (pod.get("status") or {}).get("startTime")
    if st:
        return ts(st)
    a = pod["metadata"].get("annotations") or {}
    return float(a[ANN["released-at"]]) if ANN["released-at"] in a else None
