#!/usr/bin/env python3
"""Virtual-topology lab for the REAL kubernetes-sigs/dra-example-driver on kind (no driver patch).

  python3 topo.py plan              offline: devices per node + expected result of every scenario
  python3 topo.py selftest          offline: sanity-check the expectation model
  python3 topo.py up [--recreate]   kind cluster + driver releases + DeviceClasses
  python3 topo.py apply             re-apply topology.yaml to the running cluster
  python3 topo.py status            nodes, driver pods, live ResourceSlices vs topology.yaml
  python3 topo.py show S5b          print the generated ResourceClaim (apply it by hand if you like)
  python3 topo.py test [IDs...]     run scenarios, compare with expectation, write results/
  python3 topo.py gen task.yaml     claim generator: task spec -> ResourceClaim (--offline: from topology.yaml)
  python3 topo.py score task.yaml   scorer: rank placements, print the pinned claim (--scorer, --k, --offline)
  python3 topo.py explain S5d --offline   feasibility check: per node/stage why a claim can or cannot be allocated
                                          (scenario ID replayed offline, or a claim YAML: live, or --offline)
  python3 topo.py down              delete the cluster
"""
import argparse, concurrent.futures as cf, datetime, json, math, os, re, shutil, subprocess, sys, time
import random

import yaml
import claimgen
from scoring import SCORERS, enforce
from scoring.inventory import Gpu, Inventory, Nic, candidates as place_candidates, frag_penalty, quality

HERE = os.path.dirname(os.path.abspath(__file__))
BUILD = os.path.join(HERE, "build")
CLUSTER = "dra-lab"
CTX = f"kind-{CLUSTER}"
NS = "dra-example-driver"
NODE_IMAGE = ("kindest/node:v1.37.0@sha256:"
              "a1ed56cfb0e7b93589bdf97c8cd566405a265939e3620fc4f5de89adff580ae5")
DRIVER_IMAGE_REPO, DRIVER_IMAGE_TAG = "local/dra-example-driver", "lab"
PCIE = "resource.kubernetes.io/pcieRoot"
DEFAULT_ROOTS = ["pci0000:00", "pci0000:80"]
GPU_MEM_GI, GPU_COMPUTE = 80, 100            # fixed by the unpatched driver
GPU_MODEL = "LATEST-GPU-MODEL"               # fixed by the unpatched driver
os.environ["PATH"] = os.path.expanduser("~/.local/bin") + os.pathsep + os.environ["PATH"]


def die(msg):
    sys.exit(f"ERROR: {msg}")


# ---------------------------------------------------------------- topology model (offline)
class Node:
    def __init__(self, nid, spec):
        if not re.fullmatch(r"[a-z][a-z0-9]*", nid):
            die(f"node id '{nid}': use lowercase letters/digits (it becomes part of a DNS driver name)")
        g, n = spec.get("gpus") or {}, spec.get("nics") or {}
        self.id = nid
        self.n_gpu = int(g.get("count", 0))
        self.gpu_roots = list(g.get("pcieRoots") or DEFAULT_ROOTS)
        self.parts = int(g.get("partitions", 0))
        self.share = bool(g.get("shareable", False))
        self.n_nic = int(n.get("count", 0))
        self.nic_roots = list(n.get("pcieRoots") or DEFAULT_ROOTS)
        if self.n_gpu < 1:
            die(f"node {nid}: gpus.count must be >= 1")
        if self.parts and self.share:
            die(f"node {nid}: partitions and shareable cannot be combined in this lab")
        if self.parts and GPU_MEM_GI % self.parts:
            die(f"node {nid}: partitions must divide {GPU_MEM_GI} (got {self.parts})")
        self.gpu_driver, self.nic_driver = f"gpu-{nid}.example.com", f"nic-{nid}.example.com"

    @property
    def mode(self):
        return "partitioned" if self.parts else "shareable" if self.share else "plain"

    def gpus(self):   # what the driver publishes: (device, root, mem_gi, kind)
        out = []
        for i in range(self.n_gpu):
            root = self.gpu_roots[i % len(self.gpu_roots)]
            if self.parts:
                out += [(f"gpu-{i}-partition-{j}", root, GPU_MEM_GI // self.parts, "partition") for j in range(self.parts)]
                out.append((f"gpu-{i}-full", root, GPU_MEM_GI, "full"))
            else:
                out.append((f"gpu-{i}", root, GPU_MEM_GI, "shared" if self.share else "plain"))
        return out

    def nics(self):
        return [(f"nic-{i}", self.nic_roots[i % len(self.nic_roots)]) for i in range(self.n_nic)]


def load_topology(path=None):
    raw = yaml.safe_load(open(path or os.path.join(HERE, "topology.yaml")))
    if not raw or not raw.get("nodes"):
        die("topology.yaml has no nodes")
    return {nid: Node(nid, spec) for nid, spec in raw["nodes"].items()}


def load_scenarios(path=None):
    return yaml.safe_load(open(path or os.path.join(HERE, "scenarios.yaml")))["scenarios"]


def drivers(topo, mode, nic=False):
    if nic:
        return [n.nic_driver for n in topo.values() if n.n_nic and n.mode == "plain"]
    return [n.gpu_driver for n in topo.values() if n.mode == mode]


def comp_for(gi):
    return math.ceil(gi * GPU_COMPUTE / GPU_MEM_GI)


def expect(sc, topo):
    """What a correct allocator should do on an empty cluster: dict(claims, alloc, nodes)."""
    k = sc["kind"]
    if k == "gpu_nic":
        G, feas = sc["gpus"], set()
        for n in topo.values():
            if n.mode != "plain" or not n.n_nic:
                continue
            if sc.get("constrain", True):
                for r in {g[1] for g in n.gpus()}:
                    if sum(g[1] == r for g in n.gpus()) >= G and sum(x[1] == r for x in n.nics()) >= 1:
                        feas.add(n.id)
            elif len(n.gpus()) >= G:
                feas.add(n.id)
        return dict(claims=1, alloc=1 if feas else 0, nodes=feas)
    if k == "fragmentation":
        reserved = {(item["node"], item["root"]): item["gpus"] for item in sc["occupy"]}
        feas = set()
        for n in topo.values():
            if n.mode != "plain" or (sc.get("target_node") and n.id != sc["target_node"]):
                continue
            for root in {g[1] for g in n.gpus()}:
                available = sum(g[1] == root for g in n.gpus()) - reserved.get((n.id, root), 0)
                if available >= sc["gpus"] and sum(x[1] == root for x in n.nics()) >= 1:
                    feas.add(n.id)
        return dict(claims=1, alloc=1 if feas else 0, nodes=feas)
    if k == "partition_slice":
        S, per, nodes = sc["slices"], 0, set()
        for n in topo.values():
            if n.mode != "partitioned":
                continue
            el = [g for g in n.gpus() if g[3] == "partition" and sc["min_gi"] <= g[2] <= sc["max_gi"]]
            if len(el) >= S:
                nodes.add(n.id)
            per += len(el) // S
        return dict(claims=sc["claims"], alloc=min(sc["claims"], per), nodes=nodes)
    if k == "capacity_share":
        gpus = [[n.id, GPU_MEM_GI, GPU_COMPUTE] for n in topo.values() if n.mode == "shareable"
                for _ in range(n.n_gpu)]
        placed, nodes = 0, set()
        for gi in sc["claims_gi"]:
            for g in gpus:
                if g[1] >= gi and g[2] >= comp_for(gi):
                    g[1] -= gi; g[2] -= comp_for(gi); placed += 1; nodes.add(g[0]); break
        return dict(claims=len(sc["claims_gi"]), alloc=placed, nodes=nodes)
    # ---- Phase 1 group A: core claim shapes (all on plain nodes, empty cluster)
    plain = [n for n in topo.values() if n.mode == "plain"]
    if k == "alloc_all":
        nodes = {sc["node"]} if sc.get("node") else {n.id for n in plain}
        return dict(claims=1, alloc=1 if nodes else 0, nodes=nodes, running=1 if nodes else 0)
    if k == "multi_request":
        nodes = {n.id for n in plain if n.n_gpu >= sum(sc["counts"])}
        return dict(claims=1, alloc=1 if nodes else 0, nodes=nodes, running=1 if nodes else 0)
    if k == "cel_attr":
        nodes = {n.id for n in plain if any(gpu_matches(sc, g) for g in n.gpus())}
        return dict(claims=1, alloc=1 if nodes else 0, nodes=nodes, running=1 if nodes else 0)
    if k == "claim_template":
        alloc = min(sc["pods"], sum(n.n_gpu for n in plain))
        return dict(claims=sc["pods"], alloc=alloc, nodes={n.id for n in plain}, running=alloc)
    if k == "shared_claim":
        pods = 2 if sc["mode"] == "pods" else 1
        return dict(claims=1, alloc=1 if plain else 0, nodes={n.id for n in plain}, running=pods if plain else 0)
    if k == "opaque_config":
        ok = sc["node"] in {n.id for n in plain} and topo[sc["node"]].n_gpu >= 2
        return dict(claims=1, alloc=int(ok), nodes={sc["node"]} if ok else set(), running=int(ok))
    # ---- Phase 1 group C: negative cases (expected infeasible; feasibility still computed from topology)
    if k == "negative":
        c = sc["case"]
        if c == "count":
            feas = any(n.n_gpu >= sc["gpus"] for n in plain)
        elif c == "cel_model":
            feas = bool(plain) and sc["model"] == GPU_MODEL
        elif c == "class":
            feas = sc["device_class"] in {d["metadata"]["name"] for d in device_classes(topo)}
        elif c == "constraint":
            feas = any(any(g[1] == sc["root"] for g in n.gpus()) and any(x[1] == sc["root"] for x in n.nics())
                       for n in plain)
        else:  # all_busy: a held GPU on the node makes allocationMode All impossible
            feas = False
        hold = int(c == "all_busy")
        return dict(claims=1 + hold, alloc=int(feas) + hold, nodes=set(), running=int(feas) + hold)
    # ---- Phase 1 group B: advanced features that are on by default
    if k == "first_available":
        pick = next((a["name"] for a in sc["alternatives"] if alt_feasible(sc, a, plain)), None)
        return dict(claims=1, alloc=int(bool(pick)), nodes=set(), running=int(bool(pick)), pick=pick)
    if k == "admin_access":   # a normal hold of every GPU on the node, then the admin claim on the same GPUs
        n = int(sc["labeled"])
        return dict(claims=1 + n, alloc=1 + n, nodes={sc["node"]}, running=1 + n)
    if k == "nic_share":
        cap = [[NIC_GBPS, NIC_GBPS] for _ in range(topo[sc["node"]].n_nic)]
        placed = 0
        for ig, eg in sc["claims"]:
            for c in cap:
                if c[0] >= ig and c[1] >= eg:
                    c[0] -= ig; c[1] -= eg; placed += 1
                    break
        return dict(claims=len(sc["claims"]), alloc=placed, nodes={sc["node"]} if placed else set(), running=placed)
    if k == "taint":
        n = {"noschedule": (2, 1), "noexecute": (2, 2), "toleration_seconds": (1, 1)}[sc["mode"]]
        return dict(claims=n[0], alloc=n[1], nodes={sc["node"]}, running=n[1])
    # ---- claim generator golden tests: expectations are stated in scenarios.yaml (golden), not derived
    if k == "generated":
        e = sc["expect"]
        return dict(claims=1, alloc=e["alloc"], nodes=set(e.get("nodes", [])), running=e["alloc"], pick=e.get("pick"))
    # ---- live scorer demo: hold -> job1 (scored or default) -> strict probe. Predicted offline with the same scorer.
    if k == "score_demo":
        inv = demo_inventory(sc, Inventory.from_topology(topo))
        if sc["arm"] == "dra_default":            # node choice is the scheduler's: not predictable
            return dict(claims=3, alloc=None, nodes=set(), running=None)
        p = SCORERS[sc["arm"]].rank(inv, sc["task"], random.Random(0))[0]
        inv.take(p)
        ok = int(bool(place_candidates(inv, sc["probe"])))
        return dict(claims=3, alloc=2 + ok, nodes={p.node}, running=2 + ok, pick=p)
    die(f"unknown scenario kind {k}")


def demo_inventory(sc, inv):
    """Apply the scenario's hold (first-fit GPUs on the hold node, as the hold claim gets them) to an inventory."""
    h = sc["hold"]
    inv.used |= {(h["node"], g.name) for g in inv.free(h["node"])[:h["gpus"]]}
    return inv


CORE_KINDS = ("alloc_all", "multi_request", "cel_attr", "claim_template", "shared_claim", "opaque_config", "negative",
              "first_available", "admin_access", "nic_share", "taint", "generated", "score_demo")
NEG_CASES = ("count", "cel_model", "class", "constraint", "all_busy")
TAINT_MODES = ("noschedule", "noexecute", "toleration_seconds")
NIC_GBPS = 100                                # fixed by the unpatched driver (ingress and egress each)
TAINT_KEY = "lab.example.com/unhealthy"


def alt_feasible(sc, a, plain):
    """first_available: can alternative a (count, optional model) be met on an empty cluster?"""
    if a.get("model") and a["model"] != GPU_MODEL:
        return False
    c = a.get("count", 1)
    for n in plain:
        if not sc.get("nic"):
            if n.n_gpu >= c:
                return True
        elif any(sum(g[1] == r for g in n.gpus()) >= c and any(x[1] == r for x in n.nics()) for r in {g[1] for g in n.gpus()}):
            return True
    return False


def gpu_matches(sc, g):
    """cel_attr: does published GPU g=(dev, root, mem, kind) satisfy the scenario's index/root filter?"""
    idx = int(g[0].split("-")[1])
    return (sc.get("index") is None or idx == sc["index"]) and (sc.get("root") is None or g[1] == sc["root"])


def validate_scenarios(scs):
    for sc in scs:
        if sc["kind"] == "partition_slice" and sc["max_gi"] >= GPU_MEM_GI:
            die(f"{sc['id']}: max_gi must be < {GPU_MEM_GI} (otherwise the 'full' device also matches)")
        if sc["kind"] == "capacity_share" and any(g > GPU_MEM_GI or g < 1 for g in sc["claims_gi"]):
            die(f"{sc['id']}: claims_gi must be 1..{GPU_MEM_GI}")
        if sc["kind"] == "cel_attr" and sc.get("index") is None and sc.get("root") is None:
            die(f"{sc['id']}: cel_attr needs index and/or root")
        if sc["kind"] == "shared_claim" and sc.get("mode") not in ("containers", "pods", "init"):
            die(f"{sc['id']}: shared_claim mode must be containers, pods or init")
        if sc["kind"] == "negative" and sc.get("case") not in NEG_CASES:
            die(f"{sc['id']}: negative case must be one of {', '.join(NEG_CASES)}")
        if sc["kind"] == "taint" and sc.get("mode") not in TAINT_MODES:
            die(f"{sc['id']}: taint mode must be one of {', '.join(TAINT_MODES)}")


# ---------------------------------------------------------------- manifests (offline)
def cel_mem_range(drvs, lo, hi):
    ors = [f'(device.driver == "{d}" && device.capacity["{d}"].memory.compareTo(quantity("{lo}Gi")) >= 0 '
           f'&& device.capacity["{d}"].memory.compareTo(quantity("{hi}Gi")) <= 0)' for d in drvs]
    return " || ".join(ors) or "false"


def device_classes(topo):
    def dc(name, drvs):
        expr = "device.driver in [" + ", ".join(f"'{d}'" for d in drvs) + "]" if drvs else "false"
        return {"apiVersion": "resource.k8s.io/v1", "kind": "DeviceClass", "metadata": {"name": name},
                "spec": {"selectors": [{"cel": {"expression": expr}}]}}
    return [dc("topo-gpu", drivers(topo, "plain")), dc("topo-nic", drivers(topo, None, nic=True)),
            dc("topo-part", drivers(topo, "partitioned")), dc("topo-share", drivers(topo, "shareable"))]


def claim_obj(name, requests, constraints=None):
    d = {"requests": requests}
    if constraints:
        d["constraints"] = constraints
    return {"apiVersion": "resource.k8s.io/v1", "kind": "ResourceClaim",
            "metadata": {"name": name, "labels": {"lab": "test"}}, "spec": {"devices": d}}


def pod_obj(name, claim):
    return {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": name, "labels": {"lab": "test"}},
            "spec": {"terminationGracePeriodSeconds": 0,
                     "containers": [{"name": "c", "image": "busybox:1.36", "command": ["sh", "-c", "env; sleep 9999"],
                                     "resources": {"claims": [{"name": "g"}]}}],
                     "resourceClaims": [{"name": "g", "resourceClaimName": claim}]}}


def build_claims(sc, topo):
    """-> list of claim manifests for the scenario."""
    k, base, out = sc["kind"], sc["id"].lower(), []
    if k in ("gpu_nic", "fragmentation"):
        reqs = [{"name": "gpus", "exactly": {"deviceClassName": "topo-gpu", "count": sc["gpus"]}},
                {"name": "nic", "exactly": {"deviceClassName": "topo-nic", "count": 1}}]
        cons = [{"requests": ["gpus", "nic"], "matchAttribute": PCIE}] if sc.get("constrain", True) else None
        out.append(claim_obj(f"{base}-0", reqs, cons))
    elif k == "partition_slice":
        cel = cel_mem_range(drivers(topo, "partitioned"), sc["min_gi"], sc["max_gi"])
        for i in range(sc["claims"]):
            out.append(claim_obj(f"{base}-{i}", [{"name": "slice", "exactly": {
                "deviceClassName": "topo-part", "count": sc["slices"], "selectors": [{"cel": {"expression": cel}}]}}]))
    elif k == "capacity_share":
        for i, gi in enumerate(sc["claims_gi"]):
            out.append(claim_obj(f"{base}-{i}", [{"name": "share", "exactly": {
                "deviceClassName": "topo-share",
                "capacity": {"requests": {"memory": f"{gi}Gi", "compute": str(comp_for(gi))}}}}]))
    return out


# ---- Phase 1 group A builders
def gpu_req(name, count=1, cel=None, all_=False):
    ex = {"deviceClassName": "topo-gpu"}
    if all_:
        ex["allocationMode"] = "All"
    else:
        ex["count"] = count
    if cel:
        ex["selectors"] = [{"cel": {"expression": cel}}]
    return {"name": name, "exactly": ex}


def template_obj(name, requests):
    return {"apiVersion": "resource.k8s.io/v1", "kind": "ResourceClaimTemplate",
            "metadata": {"name": name, "labels": {"lab": "test"}},
            "spec": {"metadata": {"labels": {"lab": "test"}}, "spec": {"devices": {"requests": requests}}}}


def mk_pod(name, refs, containers=("c",), init=None, node=None):
    """refs: {ref_name: ("claim" | "template", object_name)}. Every container (and the init container) uses every ref."""
    use = [{"name": r} for r in refs]
    ctr = lambda c, cmd: {"name": c, "image": "busybox:1.36", "command": ["sh", "-c", cmd], "resources": {"claims": use}}
    spec = {"terminationGracePeriodSeconds": 0,
            "containers": [ctr(c, "env; sleep 9999") for c in containers],
            "resourceClaims": [{"name": r, ("resourceClaimName" if kind == "claim" else "resourceClaimTemplateName"): obj}
                               for r, (kind, obj) in refs.items()]}
    if init:
        spec["initContainers"] = [ctr(init, "env")]
    if node:
        spec["nodeSelector"] = {"lab-node": node}
    return {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": name, "labels": {"lab": "test"}}, "spec": spec}


def gpu_config(driver, sharing):
    return {"opaque": {"driver": driver, "parameters": {
        "apiVersion": "gpu.resource.example.com/v1alpha1", "kind": "GpuConfig", "sharing": sharing}}}


def model_cel(plain, model):
    return " || ".join(f'(device.driver == "{n.gpu_driver}" && device.attributes["{n.gpu_driver}"].model == "{model}")'
                       for n in plain) or "false"


def staged(objs, stage="pre"):
    for o in objs:
        o["metadata"].setdefault("labels", {})["lab-stage"] = stage
    return objs


def taint_rule(name, driver, effect):
    return {"apiVersion": "resource.k8s.io/v1", "kind": "DeviceTaintRule", "metadata": {"name": name, "labels": {"lab": "test"}},
            "spec": {"deviceSelector": {"driver": driver}, "taint": {"key": TAINT_KEY, "value": "true", "effect": effect}}}


def tolerate(req, effect, seconds=None):
    t = {"key": TAINT_KEY, "operator": "Equal", "value": "true", "effect": effect}
    if seconds is not None:
        t["tolerationSeconds"] = seconds
    req["exactly"]["tolerations"] = [t]
    return req


def synthetic_slices(topo):
    """ResourceSlices the driver SHOULD publish for topology.yaml (same shape as live ones), for offline generation."""
    out = []
    for n in topo.values():
        devs = []
        for dev, root, mem, _ in n.gpus():
            devs.append({"name": dev, "attributes": {"index": {"int": int(dev.split("-")[1])}, "model": {"string": GPU_MODEL},
                                                     PCIE: {"string": root}},
                         "capacity": {"memory": {"value": f"{mem}Gi"}, "compute": {"value": str(GPU_COMPUTE * mem // GPU_MEM_GI)}}})
        out.append({"spec": {"driver": n.gpu_driver, "devices": devs}})
        if n.n_nic:
            out.append({"spec": {"driver": n.nic_driver, "devices": [
                {"name": dev, "attributes": {PCIE: {"string": root}},
                 "capacity": {"ingressBandwidth": {"value": f"{NIC_GBPS}G"}, "egressBandwidth": {"value": f"{NIC_GBPS}G"}}}
                for dev, root in n.nics()]}})
    return out


def caps_offline(topo):
    return claimgen.Caps(device_classes(topo), synthetic_slices(topo))


def caps_live():
    return claimgen.Caps(kjson("get", "deviceclasses")["items"], kjson("get", "resourceslices")["items"])


def inventory_live(topo):
    """Scorer inventory from the cluster: plain-node GPUs (with uuid) and NICs from ResourceSlices; GPUs in use from
    every allocated ResourceClaim (admin-access allocations do not consume devices)."""
    gpu_node = {n.gpu_driver: n.id for n in topo.values() if n.mode == "plain"}
    nic_node = {n.nic_driver: n.id for n in topo.values() if n.mode == "plain" and n.n_nic}
    gpus, nics = [], []
    for s in kjson("get", "resourceslices")["items"]:
        drv = s["spec"]["driver"]
        for dev in s["spec"].get("devices") or []:
            a = dev.get("attributes") or {}
            root = a.get(PCIE, {}).get("string")
            if drv in gpu_node:
                gpus.append(Gpu(gpu_node[drv], dev["name"], root, a["index"]["int"], drv, a.get("uuid", {}).get("string", "")))
            elif drv in nic_node:
                nics.append(Nic(nic_node[drv], dev["name"], root, drv))
    used = set()
    for c in kjson("get", "resourceclaims", "-A")["items"]:
        al = (c.get("status") or {}).get("allocation") or {}
        for r in al.get("devices", {}).get("results", []):
            if r["driver"] in gpu_node and not r.get("adminAccess"):
                used.add((gpu_node[r["driver"]], r["device"]))
    return Inventory(gpus, nics, used)


def build_core(sc, topo, caps=None):
    """-> list of objects for a Phase 1 scenario. Objects labelled lab-stage=pre are applied (and their pods
    brought to Running) before the rest. caps: claim-generator discovery (live in tests, offline otherwise)."""
    k, b = sc["kind"], sc["id"].lower()
    plain = [n for n in topo.values() if n.mode == "plain"]
    one = lambda reqs, cons=None, i=0: [claim_obj(f"{b}-{i}", reqs, cons), mk_pod(f"p-{b}-{i}", {"g": ("claim", f"{b}-{i}")})]
    if k == "score_demo":   # offline/show form; run_score_demo builds job1 from the LIVE inventory instead
        h = sc["hold"]
        objs = staged(one([gpu_req("gpus", h["gpus"], cel=f'device.driver == "{topo[h["node"]].gpu_driver}"')], i="hold"))
        for part in ("task", "probe"):
            d, _ = claimgen.compile_task(sc[part], caps or caps_offline(topo))
            objs += one(d["requests"], d.get("constraints"), i="job1" if part == "task" else "probe")
        return objs
    if k == "generated":
        devices, rep = claimgen.compile_task(sc["task"], caps or caps_offline(topo))
        objs = one(devices["requests"], devices.get("constraints"))
        objs[0]["metadata"]["annotations"] = {"lab/claimgen-report": json.dumps(rep, sort_keys=True)}
        return objs
    if k == "first_available":
        subs = []
        for a in sc["alternatives"]:
            s = {"name": a["name"], "deviceClassName": "topo-gpu", "count": a.get("count", 1)}
            if a.get("model"):
                s["selectors"] = [{"cel": {"expression": model_cel(plain, a["model"])}}]
            subs.append(s)
        reqs, cons = [{"name": "gpus", "firstAvailable": subs}], None
        if sc.get("nic"):
            reqs.append({"name": "nic", "exactly": {"deviceClassName": "topo-nic", "count": 1}})
            cons = [{"requests": ["gpus", "nic"], "matchAttribute": PCIE}]
        return one(reqs, cons)
    if k == "admin_access":
        ns = "lab-admin" if sc["labeled"] else "lab-noadmin"
        nsobj = {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": ns, "labels": (
            {"resource.kubernetes.io/admin-access": "true"} if sc["labeled"] else {})}}
        cel = f'device.driver == "{topo[sc["node"]].gpu_driver}"'
        hold = one([gpu_req("gpus", cel=cel, all_=True)], i="hold")
        req = gpu_req("gpus", cel=cel, all_=True)
        req["exactly"]["adminAccess"] = True
        main = one([req])
        for o in main:
            o["metadata"]["namespace"] = ns
        return staged([nsobj] + hold) + main
    if k == "nic_share":
        drv, out = topo[sc["node"]].nic_driver, []
        for i, (ig, eg) in enumerate(sc["claims"]):
            out += one([{"name": "nic", "exactly": {
                "deviceClassName": "topo-nic", "selectors": [{"cel": {"expression": f'device.driver == "{drv}"'}}],
                "capacity": {"requests": {"ingressBandwidth": f"{ig}G", "egressBandwidth": f"{eg}G"}}}}], i=i)
        return out
    if k == "taint":
        drv = topo[sc["node"]].gpu_driver
        cel = f'device.driver == "{drv}"'
        if sc["mode"] == "noschedule":   # taint first, then one claim without and one with a toleration
            return (staged([taint_rule(f"{b}-rule", drv, "NoSchedule")])
                    + one([gpu_req("gpu", cel=cel)], i=0) + one([tolerate(gpu_req("gpu", cel=cel), "NoSchedule")], i=1))
        if sc["mode"] == "noexecute":    # two running pods, then the taint
            return (staged(one([gpu_req("gpu", cel=cel)], i=0) + one([tolerate(gpu_req("gpu", cel=cel), "NoExecute")], i=1))
                    + [taint_rule(f"{b}-rule", drv, "NoExecute")])
        return (staged(one([tolerate(gpu_req("gpu", cel=cel), "NoExecute", sc["seconds"])], i=0))
                + [taint_rule(f"{b}-rule", drv, "NoExecute")])
    if k == "alloc_all":
        cel = f'device.driver == "{topo[sc["node"]].gpu_driver}"' if sc.get("node") else None
        return one([gpu_req("gpus", cel=cel, all_=True)])
    if k == "multi_request":
        return one([gpu_req(f"r{i}", c) for i, c in enumerate(sc["counts"])])
    if k == "cel_attr":
        conds = []
        if sc.get("index") is not None:
            conds.append('device.attributes["{D}"].index == %d' % sc["index"])
        if sc.get("root") is not None:
            dom, attr = PCIE.rsplit("/", 1)
            conds.append(f'device.attributes["{dom}"].{attr} == "{sc["root"]}"')
        cel = " || ".join(f'(device.driver == "{n.gpu_driver}" && ' + " && ".join(c.replace("{D}", n.gpu_driver) for c in conds) + ")"
                          for n in plain) or "false"
        return one([gpu_req("gpu", cel=cel)])
    if k == "claim_template":
        return [template_obj(f"{b}-tpl", [gpu_req("gpu")])] + [
            mk_pod(f"p-{b}-{i}", {"g": ("template", f"{b}-tpl")}) for i in range(sc["pods"])]
    if k == "shared_claim":
        claim, ref = claim_obj(f"{b}-0", [gpu_req("gpu")]), {"g": ("claim", f"{b}-0")}
        if sc["mode"] == "containers":
            return [claim, mk_pod(f"p-{b}-0", ref, containers=("c0", "c1"))]
        if sc["mode"] == "pods":
            return [claim, mk_pod(f"p-{b}-0", ref), mk_pod(f"p-{b}-1", ref)]
        return [claim, mk_pod(f"p-{b}-0", ref, init="init0")]
    if k == "opaque_config":
        drv = topo[sc["node"]].gpu_driver
        cel = f'device.driver == "{drv}"'
        claim = claim_obj(f"{b}-0", [gpu_req("ts", cel=cel), gpu_req("sp", cel=cel)])
        claim["spec"]["devices"]["config"] = [
            dict(requests=["ts"], **gpu_config(drv, {"strategy": "TimeSlicing", "timeSlicingConfig": {"interval": "Long"}})),
            dict(requests=["sp"], **gpu_config(drv, {"strategy": "SpacePartitioning",
                                                      "spacePartitioningConfig": {"partitionCount": 10}}))]
        return [claim, mk_pod(f"p-{b}-0", {"g": ("claim", f"{b}-0")})]
    if k == "negative":
        c = sc["case"]
        if c == "count":
            return one([gpu_req("gpus", sc["gpus"])])
        if c == "cel_model":
            return one([gpu_req("gpu", cel=model_cel(plain, sc["model"]))])
        if c == "class":
            r = gpu_req("gpu")
            r["exactly"]["deviceClassName"] = sc["device_class"]
            return one([r])
        if c == "constraint":
            dom, attr = PCIE.rsplit("/", 1)
            reqs = [gpu_req("gpus", cel=f'device.attributes["{dom}"].{attr} == "{sc["root"]}"'),
                    {"name": "nic", "exactly": {"deviceClassName": "topo-nic", "count": 1}}]
            return one(reqs, [{"requests": ["gpus", "nic"], "matchAttribute": PCIE}])
        # all_busy: stage "pre" holds one GPU on the node before the All claim is created
        cel = f'device.driver == "{topo[sc["node"]].gpu_driver}"'
        return staged(one([gpu_req("gpu", cel=cel)], i="hold")) + one([gpu_req("gpus", cel=cel, all_=True)])
    die(f"build_core: unknown kind {k}")


# ---------------------------------------------------------------- helm values (offline)
def release_values(n, nic=False):
    if nic:
        v = {"driverName": n.nic_driver, "deviceProfile": "net", "netPublishPCIeRoot": True,
             "pcieRoots": ",".join(n.nic_roots), "kubeletPlugin": {"numDevices": n.n_nic}}
    else:
        v = {"driverName": n.gpu_driver, "deviceProfile": "gpu", "gpuPublishPCIeRoot": True,
             "pcieRoots": ",".join(n.gpu_roots), "gpuAllowMultipleAllocations": n.share,
             "kubeletPlugin": {"numDevices": n.n_gpu, "gpuPartitions": n.parts}}
    v["kubeletPlugin"].update({"deviceHealth": False, "nodeSelector": {"lab-node": n.id}})
    v["image"] = {"repository": DRIVER_IMAGE_REPO, "tag": DRIVER_IMAGE_TAG, "pullPolicy": "IfNotPresent"}
    return v


def expected_slices(topo, nodename):
    """{(driver, device): (node_name, root)} the plugins should publish."""
    out = {}
    for n in topo.values():
        for dev, root, _, _ in n.gpus():
            out[(n.gpu_driver, dev)] = (nodename.get(n.id), root)
        for dev, root in n.nics():
            out[(n.nic_driver, dev)] = (nodename.get(n.id), root)
    return out


# ---------------------------------------------------------------- shell helpers
def sh(cmd, inp=None, check=True, timeout=None):
    r = subprocess.run(cmd, input=inp, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode:
        die(f"{' '.join(cmd[:6])} ...\n{r.stdout}{r.stderr}")
    return r


def kc(*a, **kw):
    return sh(["kubectl", "--context", CTX, *a], **kw).stdout


def kjson(*a):
    return json.loads(kc(*a, "-o", "json"))


def kapply(objs):
    kc("apply", "-f", "-", inp=json.dumps({"apiVersion": "v1", "kind": "List", "items": objs}))


def need_tools(*t):
    miss = [x for x in t if not shutil.which(x)]
    if miss:
        die(f"missing {', '.join(miss)} - run ./bootstrap.sh first")


def cluster_exists():
    return CLUSTER in sh(["kind", "get", "clusters"], check=False).stdout.split()


def node_map():
    """lab id -> k8s node name, from the lab-node label."""
    m = {}
    for it in kjson("get", "nodes")["items"]:
        lid = it["metadata"]["labels"].get("lab-node")
        if lid:
            m[lid] = it["metadata"]["name"]
    return m


def qgi(v):
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(Ti|Gi|Mi|Ki)?", str(v))
    if not m:
        return None
    mult = {None: 1 / 2**30, "Ki": 1 / 2**20, "Mi": 1 / 1024, "Gi": 1, "Ti": 1024}[m.group(2)]
    return float(m.group(1)) * mult


def live_slices():
    """{(driver, pool, device): {'root':..., 'mem':...}} from the cluster."""
    idx = {}
    for s in kjson("get", "resourceslices")["items"]:
        sp = s["spec"]
        for d in sp.get("devices", []):
            mem = (d.get("capacity") or {}).get("memory", {}).get("value")
            idx[(sp["driver"], sp["pool"]["name"], d["name"])] = {
                "root": (d.get("attributes") or {}).get(PCIE, {}).get("string"), "mem": qgi(mem) if mem else None}
    return idx


def slice_diff(topo):
    nm = node_map()
    want = expected_slices(topo, nm)
    ours = {n.gpu_driver for n in topo.values()} | {n.nic_driver for n in topo.values()}
    got = {(d, dev): (pool, v["root"]) for (d, pool, dev), v in live_slices().items() if d in ours}
    diffs = [f"missing {k} on {w[0]} root={w[1]}" for k, w in want.items() if got.get(k) != w and k not in got]
    diffs += [f"wrong   {k}: want {want[k]} got {got[k]}" for k in want if k in got and got[k] != want[k]]
    diffs += [f"extra   {k} {got[k]}" for k in got if k not in want]
    return diffs


# ---------------------------------------------------------------- commands
def cmd_plan(a):
    topo, scs = load_topology(), load_scenarios()
    validate_scenarios(scs)
    print("VIRTUAL TOPOLOGY (what the unpatched driver will publish)\n")
    for n in topo.values():
        roots = {}
        for dev, root, mem, kind in n.gpus():
            if kind != "full":
                roots.setdefault(root, []).append(dev if kind != "partition" else dev.replace("gpu-", "g").replace("-partition-", "p"))
        extra = f"  [{n.mode}{', '+str(n.parts)+' partitions/GPU' if n.parts else ''}]"
        print(f"  {n.id}: {n.n_gpu} GPU{extra}")
        for r, devs in roots.items():
            print(f"       {r}: {' '.join(devs)}")
        for dev, r in n.nics():
            print(f"       {r}: {dev} (NIC)")
    print("\nEXPECTED RESULTS (an ideal allocator on an empty cluster)\n")
    for sc in scs:
        e = expect(sc, topo)
        where = "on " + "/".join(sorted(e["nodes"])) if e["nodes"] else "nowhere"
        print(f"  {sc['id']:<4} {sc['title']}\n       -> {e['alloc']}/{e['claims']} claims allocated, {where}")
    print("\nParked (need a driver patch): scenario 1 NVLink domain, scenario 4 model/memory tiers")


def cmd_selftest(a):
    default = {"nodes": {
        "n1": {"gpus": {"count": 8, "pcieRoots": ["pci0000:00", "pci0000:80"]}, "nics": {"count": 1, "pcieRoots": ["pci0000:00"]}},
        "n2": {"gpus": {"count": 4, "pcieRoots": ["pci0000:00"]}, "nics": {"count": 1, "pcieRoots": ["pci0000:00"]}},
        "n3": {"gpus": {"count": 4, "pcieRoots": ["pci0000:00", "pci0000:10", "pci0000:80", "pci0000:90"]},
               "nics": {"count": 2, "pcieRoots": ["pci0000:80", "pci0000:90"]}},
        "n4": {"gpus": {"count": 2, "pcieRoots": ["pci0000:00"], "partitions": 4}},
        "n5": {"gpus": {"count": 1, "pcieRoots": ["pci0000:00"], "shareable": True}}}}
    topo = {k: Node(k, v) for k, v in default["nodes"].items()}
    want = {"S5a": (1, 1, {"n1", "n2", "n3"}), "S5b": (1, 1, {"n1", "n2"}), "S5c": (1, 1, {"n1", "n2"}),
            "S5d": (1, 0, set()), "S5x": (1, 1, {"n1", "n2", "n3"}), "S3a": (1, 1, {"n4"}), "S3b": (4, 4, {"n4"}),
            "F1": (1, 1, {"n1"}), "F2": (1, 0, set()),
            "S3c": (9, 8, {"n4"}), "S3d": (2, 2, {"n5"}), "S3e": (2, 1, {"n5"})}
    p3 = {"n1", "n2", "n3"}
    want.update({"A1": (1, 1, {"n2"}), "A2": (1, 1, p3), "A3": (1, 1, p3), "A4": (1, 1, p3), "A5": (1, 1, {"n3"}),
                 "A6": (2, 2, p3), "A7": (1, 1, p3), "A8": (1, 1, p3), "A9": (1, 1, p3), "A10": (1, 1, {"n2"}),
                 "C1": (1, 0, set()), "C2": (1, 0, set()), "C3": (1, 0, set()), "C4": (1, 0, set()), "C5": (2, 1, set()),
                 "B1a": (1, 1, set()), "B1b": (1, 1, set()), "B1c": (1, 1, set()),
                 "B2a": (2, 2, {"n2"}), "B2b": (1, 1, {"n2"}),
                 "B3a": (2, 1, {"n2"}), "B3b": (2, 2, {"n2"}), "B3c": (1, 1, {"n2"}),
                 "B8a": (2, 2, {"n2"}), "B8b": (2, 1, {"n2"}),
                 "F1u": (1, 1, {"n1", "n2"}),
                 "SC1": (3, None, set()), "SC2": (3, 3, {"n2"}), "SC3": (3, 2, {"n1"})})
    picks = {"B1a": "any", "B1b": "latest", "B1c": "two"}
    scs, bad = load_scenarios(), 0
    validate_scenarios(scs)
    by_id = {s["id"]: s for s in scs}
    for sc in scs:
        if sc["kind"] == "generated":   # golden checks of the claim generator (offline discovery from topology)
            devices, rep = claimgen.compile_task(sc["task"], caps_offline(topo))
            errs = []
            if rep["alternatives"] != sc["expect"]["alternatives"]:
                errs.append(f"alternatives {rep['alternatives']} != {sc['expect']['alternatives']}")
            if sorted(d["step"] for d in rep["dropped"]) != sorted(sc["expect"].get("dropped", [])):
                errs.append(f"dropped {[d['step'] for d in rep['dropped']]} != {sc['expect'].get('dropped', [])}")
            if sc.get("golden"):   # must be structurally identical to the hand-written scenario's claim
                hand = build_claims(by_id[sc["golden"]], topo)[0]["spec"]["devices"]
                if devices != hand:
                    errs.append(f"claim differs from golden {sc['golden']}:\n      gen  {devices}\n      hand {hand}")
            bad += bool(errs)
            print(f"[{'BAD' if errs else 'ok'}] {sc['id']} generated -> {rep['alternatives']}"
                  + (f" (golden = {sc['golden']})" if sc.get("golden") else "") + "".join("\n    " + x for x in errs))
            build_core(sc, topo)
            continue
        e = expect(sc, topo)
        got = (e["claims"], e["alloc"], e["nodes"])
        ok = got == want[sc["id"]] and (sc["id"] not in picks or e.get("pick") == picks[sc["id"]])
        bad += not ok
        print(f"[{'ok' if ok else 'BAD'}] {sc['id']} {got}" + ("" if ok else f" expected {want[sc['id']]}"))
        if sc["kind"] in CORE_KINDS:
            objs = build_core(sc, topo)
            assert any(o["kind"] == "Pod" for o in objs), sc["id"]
            for o in objs:
                assert o["kind"] == "Namespace" or sc["id"].lower() + "-" in o["metadata"]["name"], o["metadata"]["name"]
            continue
        for c in build_claims(sc, topo):
            assert c["metadata"]["name"].startswith(sc["id"].lower()), c
    # helm value keys must exist in the chart
    vp = os.path.join(HERE, "dra-example-driver/deployments/helm/dra-example-driver/values.yaml")
    if os.path.exists(vp):
        keys = yaml.safe_load(open(vp))
        for n in topo.values():
            for nic in (False, True):
                for kx, vx in release_values(n, nic).items():
                    assert kx in keys, f"chart has no value '{kx}'"
                    if isinstance(vx, dict):
                        for k2 in vx:
                            assert k2 in keys[kx], f"chart has no value '{kx}.{k2}'"
        print("[ok] helm value keys exist in the chart")
    print("selftest:", "FAILED" if bad else "all good")
    sys.exit(1 if bad else 0)


def helm_install(n, nic, vdir):
    rel = f"{'nic' if nic else 'gpu'}-{n.id}"
    vf = os.path.join(vdir, f"values-{rel}.yaml")
    yaml.safe_dump(release_values(n, nic), open(vf, "w"))
    chart = os.path.join(HERE, "dra-example-driver/deployments/helm/dra-example-driver")
    sh(["helm", "--kube-context", CTX, "upgrade", "-i", rel, chart, "-n", NS, "--create-namespace",
        "-f", vf, "--wait", "--timeout", "4m"])
    return rel


def cmd_apply(a=None):
    need_tools("kubectl", "helm")
    topo = load_topology()
    nm = node_map()
    for nid in topo:
        if nid not in nm:
            die(f"cluster has no node labelled lab-node={nid} (you added a node): python3 topo.py up --recreate")
    os.makedirs(BUILD, exist_ok=True)
    want = {f"gpu-{n.id}" for n in topo.values()} | {f"nic-{n.id}" for n in topo.values() if n.n_nic}
    have = {r["name"] for r in json.loads(sh(["helm", "--kube-context", CTX, "list", "-n", NS, "-o", "json"]).stdout or "[]")}
    for rel in sorted(have - want):
        print(f"  removing release {rel}")
        sh(["helm", "--kube-context", CTX, "uninstall", rel, "-n", NS, "--wait"])
    jobs = [(n, False) for n in topo.values()] + [(n, True) for n in topo.values() if n.n_nic]
    print(f"  installing/upgrading {len(jobs)} driver releases ...")
    with cf.ThreadPoolExecutor(4) as ex:
        for rel in ex.map(lambda j: helm_install(j[0], j[1], BUILD), jobs):
            print(f"    {rel} ready")
    kapply(device_classes(topo))
    print("  waiting for ResourceSlices to match topology.yaml ...")
    t0, diffs = time.time(), ["?"]
    while time.time() - t0 < 150:
        diffs = slice_diff(topo)
        if not diffs:
            break
        time.sleep(3)
    if diffs:
        print("  WARNING slices differ from topology:\n   " + "\n   ".join(diffs[:10]))
        sys.exit(1)
    print(f"  OK: {len(expected_slices(topo, nm))} devices published and match topology.yaml")


def cmd_up(a):
    need_tools("docker", "kind", "kubectl", "helm")
    topo = load_topology()
    if sh(["docker", "image", "inspect", f"{DRIVER_IMAGE_REPO}:{DRIVER_IMAGE_TAG}"], check=False).returncode:
        die("driver image missing: run ./bootstrap.sh")
    if cluster_exists() and a.recreate:
        sh(["kind", "delete", "cluster", "--name", CLUSTER])
    if not cluster_exists():
        os.makedirs(BUILD, exist_ok=True)
        cfg = os.path.join(BUILD, "kind.yaml")
        yaml.safe_dump({"kind": "Cluster", "apiVersion": "kind.x-k8s.io/v1alpha4",
                        "nodes": [{"role": "control-plane"}] + [{"role": "worker"}] * len(topo)}, open(cfg, "w"))
        print(f"creating kind cluster '{CLUSTER}' ({len(topo)} workers, Kubernetes v1.37) - takes a few minutes ...")
        sh(["kind", "create", "cluster", "--name", CLUSTER, "--image", NODE_IMAGE, "--config", cfg, "--wait", "5m"])
    workers = sorted([i["metadata"]["name"] for i in kjson("get", "nodes", "-l", "!node-role.kubernetes.io/control-plane")["items"]],
                     key=lambda s: (len(s), s))
    have = node_map()
    free = [w for w in workers if w not in have.values()]
    for nid in topo:
        if nid not in have:
            if not free:
                die("not enough worker nodes for topology.yaml: python3 topo.py up --recreate")
            kc("label", "node", free[0], f"lab-node={nid}", "--overwrite")
            free.pop(0)
    sh(["kind", "load", "docker-image", f"{DRIVER_IMAGE_REPO}:{DRIVER_IMAGE_TAG}", "--name", CLUSTER])
    if sh(["docker", "image", "inspect", "busybox:1.36"], check=False).returncode:
        sh(["docker", "pull", "busybox:1.36"], check=False)
    sh(["kind", "load", "docker-image", "busybox:1.36", "--name", CLUSTER], check=False)
    if "resource.k8s.io/v1" not in kc("api-versions"):
        die("resource.k8s.io/v1 is not served by this cluster")
    cmd_apply()
    print("\nlab is up -> python3 topo.py test")


def cmd_status(a):
    need_tools("kubectl")
    topo = load_topology()
    print(kc("get", "nodes", "-L", "lab-node"))
    print(kc("-n", NS, "get", "pods", "-o", "wide"))
    d = slice_diff(topo)
    print("ResourceSlices vs topology.yaml:", "MATCH" if not d else "\n  " + "\n  ".join(d))
    print(kc("get", "deviceclass"))


def cmd_show(a):
    topo = load_topology()
    sc = next((s for s in load_scenarios() if s["id"].lower() == a.id.lower()), None) or die(f"no scenario {a.id}")
    print("---\n".join(yaml.safe_dump(c, sort_keys=False) for c in device_classes(topo)))
    for c in (build_core(sc, topo) if sc["kind"] in CORE_KINDS else build_claims(sc, topo)):
        print("---\n" + yaml.safe_dump(c, sort_keys=False))


def cleanup_test_objects():
    # -A: admin-access scenarios use their own namespace. DeviceTaintRules are cluster-scoped and MUST go,
    # otherwise a leftover taint breaks every later scenario on that node.
    kc("delete", "pod,resourceclaim,resourceclaimtemplate,devicetaintrule", "-A", "-l", "lab=test",
       "--wait=true", "--timeout=120s", "--ignore-not-found", check=False)


def run_fragmentation(sc, topo, nm, keep=False):
    inv = {v: k for k, v in nm.items()}
    exp = expect(sc, topo)
    cleanup_test_objects()
    rows, notes, ok = [], [], True
    live = live_slices()
    for i, item in enumerate(sc["occupy"]):
        driver = topo[item["node"]].gpu_driver
        domain, attribute = PCIE.rsplit("/", 1)
        expr = (f'device.driver == "{driver}" && '
            f'device.attributes["{domain}"].{attribute} == "{item["root"]}"')
        name = f'{sc["id"].lower()}-hold-{i}'
        claim = claim_obj(name, [{"name": "gpus", "exactly": {"deviceClassName": "topo-gpu", "count": item["gpus"],
                                                                   "selectors": [{"cel": {"expression": expr}}]}}])
        kapply([claim, pod_obj("p-" + name, name)])
        deadline = time.time() + 30
        pod = {}
        while time.time() < deadline:
            pod = kjson("get", "pod", "p-" + name)
            if pod.get("status", {}).get("phase") == "Running":
                break
            time.sleep(2)
        allocation = (kjson("get", "resourceclaim", name).get("status") or {}).get("allocation")
        results = allocation.get("devices", {}).get("results", []) if allocation else []
        roots = {live.get((r["driver"], r["pool"], r["device"]), {}).get("root") for r in results}
        if pod.get("status", {}).get("phase") != "Running" or len(results) != item["gpus"] or roots != {item["root"]}:
            ok = False
            devices = ", ".join(f"{r['device']}@{live.get((r['driver'], r['pool'], r['device']), {}).get('root', '?')}"
                                 for r in results) or "none"
            notes.append(f"{name}: phase={pod.get('status', {}).get('phase', 'Pending')}, reserved {len(results)}/"
                         f"{item['gpus']} GPUs on {devices}; expected {item['node']} {item['root']}")
        else:
            devices = ", ".join(r["device"] for r in results)
            rows.append(f"{name}: Running on {item['node']}: {devices}@{item['root']}")

    target = build_claims(sc, topo)[0]
    target_name = target["metadata"]["name"]
    target_pod = pod_obj("p-" + target_name, target_name)
    if sc.get("target_node"):
        target_pod["spec"]["nodeSelector"] = {"lab-node": sc["target_node"]}
    kapply([target, target_pod])
    deadline = time.time() + (150 if exp["alloc"] else 18)
    pod = {}
    while time.time() < deadline:
        pod = kjson("get", "pod", "p-" + target_name)
        if pod.get("status", {}).get("phase") == "Running":
            break
        time.sleep(2)
    allocation = (kjson("get", "resourceclaim", target_name).get("status") or {}).get("allocation")
    results = allocation.get("devices", {}).get("results", []) if allocation else []
    phase = pod.get("status", {}).get("phase", "Pending")
    if results:
        devices = []
        for result in results:
            info = live.get((result["driver"], result["pool"], result["device"]), {})
            devices.append((result, info))
        node = inv.get(devices[0][0]["pool"], devices[0][0]["pool"])
        desc = ", ".join(f"{r['device']}@{info.get('root', '?')}" for r, info in devices)
        rows.append(f"{target_name}: {phase} on {node}: {desc}")
        if not exp["alloc"] or (exp["nodes"] and node not in exp["nodes"]):
            ok = False
        roots = {info.get("root") for _, info in devices}
        gpu_count = sum(r.get("request") == "gpus" for r, _ in devices)
        nic_count = sum(r.get("request") == "nic" for r, _ in devices)
        if phase != "Running" or gpu_count != sc["gpus"] or nic_count != 1 or len(roots) != 1:
            ok = False
        if phase == "Running":   # CDI injection check (same as every other scenario): pod sees exactly its devices
            got = env_devices(Live(nm).env("p-" + target_name, "c"))
            if got != {r["device"] for r, _ in devices}:
                ok = False
                notes.append(f"{target_name}: env shows {sorted(got)}, allocated {sorted(r['device'] for r, _ in devices)}")
        if sc.get("info_only"):
            held = {(o["node"], o["root"]) for o in sc["occupy"]}
            on_held = any((node, info.get("root")) in held for _, info in devices)
            notes.append(f"INFO default DRA chose {node} ({'the fragmented root' if on_held else 'an intact root'})")
    else:
        message = next((c.get("message", "") for c in pod.get("status", {}).get("conditions", [])
                        if c.get("type") == "PodScheduled"), "")
        rows.append(f"{target_name}: Pending  {message[:110]}")
        if exp["alloc"]:
            ok = False
    if not keep:
        cleanup_test_objects()
    target_state = "allocated" if results else "Pending"
    expected = "target allocated" if exp["alloc"] else "target Pending"
    return dict(id=sc["id"], title=sc["title"], ok=ok, expected=expected,
                got=f"target {target_state}", rows=rows, notes=notes)


class Live:
    """Snapshot of the cluster after a scenario settled, with lookup helpers."""
    def __init__(self, nm):
        self.inv = {v: k for k, v in nm.items()}
        self.slices = live_slices()
        self.pods = {p["metadata"]["name"]: p for p in kjson("get", "pods", "-A", "-l", "lab=test")["items"]}
        self.claims = {c["metadata"]["name"]: c for c in kjson("get", "resourceclaims", "-A")["items"]}

    def phase(self, pod):
        return self.pods.get(pod, {}).get("status", {}).get("phase", "Missing")

    def claim_name(self, pod, ref):
        """Real claim name behind a pod's claim ref (resolves template-generated claims)."""
        r = ref.get("resourceClaimName")
        if r:
            return r
        st = self.pods.get(pod, {}).get("status", {}).get("resourceClaimStatuses") or []
        return next((s.get("resourceClaimName") for s in st if s["name"] == ref["name"]), None)

    def results(self, claim):
        al = ((self.claims.get(claim) or {}).get("status") or {}).get("allocation")
        return al["devices"]["results"] if al else []

    def node(self, results):
        return self.inv.get(results[0]["pool"], results[0]["pool"]) if results else None

    def root(self, r):
        return self.slices.get((r["driver"], r["pool"], r["device"]), {}).get("root")

    def env(self, pod, container):
        """All KEY=VALUE lines the container printed with `env`."""
        ns = self.pods.get(pod, {}).get("metadata", {}).get("namespace", "default")
        logs = kc("logs", "-n", ns, pod, "-c", container, check=False)
        return dict(re.findall(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", logs, re.M))

    def why(self, pod, n=110):
        conds = self.pods.get(pod, {}).get("status", {}).get("conditions", [])
        return next((c.get("message", "") for c in conds if c["type"] == "PodScheduled"), "")[:n]


def unschedulable(pod):
    """The scheduler tried and gave up (not merely 'not yet scheduled')."""
    return any(c["type"] == "PodScheduled" and c["status"] == "False" and c.get("reason") == "Unschedulable"
               for c in pod.get("status", {}).get("conditions", []))


def wait_pods(until, timeout):
    """Poll lab pods until until({name: pod}) is true. -> True if reached."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        if until({p["metadata"]["name"]: p for p in kjson("get", "pods", "-A", "-l", "lab=test")["items"]}):
            return True
        time.sleep(2)
    return False


def env_key(dev):
    """Driver's env prefix for a device: gpu-0-partition-1 -> GPU_DEVICE_0_PARTITION_1."""
    return "GPU_DEVICE_" + dev[4:].upper().replace("-", "_")


def env_devices(env):
    """Devices the driver injected into a container. GPUs: GPU_DEVICE_<id>=gpu-...;
    NICs: <CLASS>_DEVICE_NIC_<n>_RESOURCE_CLAIM=<uid> (written by the kubelet plugin's CDI handler)."""
    gpus = {v for k, v in env.items() if k.startswith("GPU_DEVICE_") and v.startswith("gpu-")}
    nics = {"nic-" + m.group(1) for k in env for m in [re.fullmatch(r"[A-Z]+_DEVICE_NIC_(\d+)_RESOURCE_CLAIM", k)] if m}
    return gpus | nics


def qdec(v):
    """Decimal-SI quantity -> float ('10G' -> 1e10)."""
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([kMGT]?)", str(v))
    return float(m.group(1)) * {"": 1, "k": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}[m.group(2)] if m else None


def gone_or_evicted(pod):
    """Pod deleted, being deleted, or terminated: what a NoExecute eviction looks like."""
    return (not pod or bool(pod.get("metadata", {}).get("deletionTimestamp"))
            or pod.get("status", {}).get("phase") in ("Failed", "Succeeded"))


def core_checks(sc, topo, lv, pods, claims):
    """Kind-specific checks. claims: {claim_name: results}. -> list of failure notes."""
    k, bad = sc["kind"], []
    allocated = {cn: res for cn, res in claims.items() if res}
    if k == "alloc_all":
        for cn, res in allocated.items():
            n = lv.node(res)
            if n in topo and len(res) != topo[n].n_gpu:
                bad.append(f"{cn}: got {len(res)} GPUs, node {n} has {topo[n].n_gpu}")
    elif k == "multi_request":
        for cn, res in allocated.items():
            for i, c in enumerate(sc["counts"]):
                got = sum(r["request"] == f"r{i}" for r in res)
                if got != c:
                    bad.append(f"{cn}: request r{i} got {got} devices, wanted {c}")
            if len({r["device"] for r in res}) != len(res):
                bad.append(f"{cn}: a device was handed out twice")
    elif k == "cel_attr":
        for cn, res in allocated.items():
            for r in res:
                if not gpu_matches(sc, (r["device"], lv.root(r), None, None)):
                    bad.append(f"{cn}: {r['device']}@{lv.root(r)} does not satisfy the selector")
    elif k == "claim_template":
        if len(claims) != sc["pods"]:
            bad.append(f"expected {sc['pods']} generated claims, found {len(claims)}")
        devs = [(r["pool"], r["device"]) for res in allocated.values() for r in res]
        if len(devs) != len(set(devs)):
            bad.append("two generated claims got the same GPU")
    elif k == "shared_claim":
        if len(claims) != 1:
            bad.append(f"pods resolved to {len(claims)} claims, expected 1 shared claim")
        if sc["mode"] == "pods":
            nodes = {p["spec"].get("nodeName") for p in lv.pods.values()}
            if len(nodes) != 1:
                bad.append(f"sharing pods landed on different nodes {sorted(map(str, nodes))}")
            for cn in allocated:
                rf = (lv.claims[cn].get("status") or {}).get("reservedFor") or []
                if len(rf) != 2:
                    bad.append(f"{cn}: reservedFor has {len(rf)} pods, expected 2")
    elif k == "opaque_config":
        want = {"ts": {"SHARING_STRATEGY": "TimeSlicing", "TIMESLICE_INTERVAL": "Long"},
                "sp": {"SHARING_STRATEGY": "SpacePartitioning", "PARTITION_COUNT": "10"}}
        for p in pods:
            pn = p["metadata"]["name"]
            if lv.phase(pn) != "Running":
                continue
            env = lv.env(pn, "c")
            for res in allocated.values():
                for r in res:
                    for key, val in want.get(r["request"], {}).items():
                        got = env.get(f"{env_key(r['device'])}_{key}")
                        if got != val:
                            bad.append(f"{pn}: {r['device']} ({r['request']}) {key}={got}, expected {val}")
    elif k == "negative" and not (expect(sc, topo)["alloc"] - int(sc["case"] == "all_busy")):
        for p in pods:
            pn = p["metadata"]["name"]
            if p["metadata"]["labels"].get("lab-stage") == "pre":
                continue
            if not unschedulable(lv.pods.get(pn, {})):
                bad.append(f"{pn}: expected PodScheduled=False/Unschedulable, phase {lv.phase(pn)}")
    elif k == "first_available":
        exp = expect(sc, topo)
        alt = next(a for a in sc["alternatives"] if a["name"] == exp["pick"]) if exp["pick"] else None
        for cn, res in allocated.items():
            gpus = [r for r in res if r["request"].startswith("gpus")]
            chosen = {r["request"] for r in gpus}
            if alt and chosen != {f"gpus/{alt['name']}"}:
                bad.append(f"{cn}: chose {sorted(chosen)}, expected gpus/{alt['name']}")
            if alt and len(gpus) != alt.get("count", 1):
                bad.append(f"{cn}: got {len(gpus)} GPUs, alternative {alt['name']} asks {alt.get('count', 1)}")
            if sc.get("nic") and len({lv.root(r) for r in res}) != 1:
                bad.append(f"{cn}: GPUs + NIC span roots {sorted(map(str, {lv.root(r) for r in res}))}")
    elif k == "admin_access":
        hold = set()
        for cn, res in allocated.items():
            if cn.endswith("-hold"):
                hold = {(r["pool"], r["device"]) for r in res}
        for cn, res in allocated.items():
            if cn.endswith("-hold"):
                continue
            if not all(r.get("adminAccess") for r in res):
                bad.append(f"{cn}: allocation results lack adminAccess=true")
            if {(r["pool"], r["device"]) for r in res} != hold:
                bad.append(f"{cn}: admin claim got different GPUs than the held ones (expected the SAME, in-use GPUs)")
        for p in pods:
            pn = p["metadata"]["name"]
            if not pn.endswith("-hold") and lv.phase(pn) == "Running":
                v = lv.env(pn, "c").get("DRA_ADMIN_ACCESS")
                if v != "true":
                    bad.append(f"{pn}: DRA_ADMIN_ACCESS={v}, expected true")
    elif k == "nic_share":
        devs = set()
        for i, (ig, eg) in enumerate(sc["claims"]):
            cn, pn = f"{sc['id'].lower()}-{i}", f"p-{sc['id'].lower()}-{i}"
            for r in claims.get(cn, []):
                devs.add((r["pool"], r["device"]))
                cc = r.get("consumedCapacity") or {}
                for key, gb in (("ingressBandwidth", ig), ("egressBandwidth", eg)):
                    if qdec(cc.get(key)) != gb * 1e9:
                        bad.append(f"{cn}: consumed {key}={cc.get(key)}, requested {gb}G")
                if lv.phase(pn) == "Running":
                    env = lv.env(pn, "c")
                    n = r["device"][4:]
                    for key, gb in (("INGRESS_RATE", ig), ("EGRESS_RATE", eg)):
                        got = env.get(f"NET_DEVICE_{n}_{key}")
                        if got is None or float(got) != gb * 1e9:
                            bad.append(f"{pn}: NET_DEVICE_{n}_{key}={got}, expected {int(gb * 1e9)}")
        if topo[sc["node"]].n_nic == 1 and len(devs) > 1:
            bad.append(f"claims landed on {len(devs)} devices, node has 1 NIC")
    elif k == "generated":
        e, t = sc["expect"], sc["task"]
        main_name = "gpu" if t["class"] == "inference" else "gpus"
        for cn, res in allocated.items():
            main = [r for r in res if r["request"].split("/")[0] == main_name]
            if len(main) != t.get("gpus", 1):
                bad.append(f"{cn}: got {len(main)} GPUs, task asked {t.get('gpus', 1)} (count must never change)")
            chosen = {r["request"] for r in main}
            want = {f"{main_name}/{e['pick']}"} if e.get("pick") else {main_name}
            if chosen != want:
                bad.append(f"{cn}: chose {sorted(chosen)}, expected {sorted(want)}")
            roots = {lv.root(r) for r in res}
            if e.get("one_root") and len(roots) != 1:
                bad.append(f"{cn}: devices span roots {sorted(map(str, roots))}")
            if e.get("pick") == "partition" and not all("partition" in r["device"] for r in main):
                bad.append(f"{cn}: partition form chosen but got {[r['device'] for r in main]}")
            if e.get("pick") == "share":
                got = (main[0].get("consumedCapacity") or {}).get("memory") if main else None
                if qgi(got) != float(t["gpu_memory_gi"]):
                    bad.append(f"{cn}: consumed memory {got}, task needs {t['gpu_memory_gi']}Gi")
    return bad


def run_core(sc, topo, nm, keep=False):
    """Phase 1 group A: apply claims/templates/pods, wait, then verify allocation, pod state and injected env."""
    exp = expect(sc, topo)
    gen_rows, gen_bad = [], []
    if sc["kind"] == "generated":   # the generator reads the LIVE cluster; offline discovery must agree with it
        live_caps = caps_live()
        if live_caps.summary() != caps_offline(topo).summary():
            gen_bad.append("generator discovery: live ResourceSlices/DeviceClasses differ from topology.yaml")
        objs = build_core(sc, topo, live_caps)
        rep = json.loads(objs[0]["metadata"]["annotations"]["lab/claimgen-report"])
        gen_rows.append(f"generator: alternatives={rep['alternatives']} dropped="
                        f"{[d['step'] + ': ' + d['reason'] for d in rep['dropped']]} warnings={rep['warnings']}")
    else:
        objs = build_core(sc, topo)
    pods = [o for o in objs if o["kind"] == "Pod"]
    names = [p["metadata"]["name"] for p in pods]
    pre = [o for o in objs if o["metadata"]["labels"].get("lab-stage") == "pre"]
    main = [o for o in objs if o not in pre]
    cleanup_test_objects()
    if pre:   # setup objects (e.g. a GPU hold) must be Running before the objects under test exist
        kapply(pre)
        pre_pods = [o["metadata"]["name"] for o in pre if o["kind"] == "Pod"]
        wait_pods(lambda ps: all(ps.get(n, {}).get("status", {}).get("phase") == "Running" for n in pre_pods), 150)
    if sc.get("reject"):   # the API server itself must refuse the objects under test
        r = sh(["kubectl", "--context", CTX, "apply", "-f", "-"], check=False,
               inp=json.dumps({"apiVersion": "v1", "kind": "List", "items": main}))
        msg = (r.stderr or r.stdout).strip().replace("\n", " ")
        ok = r.returncode != 0 and sc["reject"] in msg
        if not keep:
            cleanup_test_objects()
        return dict(id=sc["id"], title=sc["title"], ok=ok, expected=f"API rejects (message has '{sc['reject']}')",
                    got="rejected" if r.returncode else "ACCEPTED", rows=[f"API: {msg[:400]}"], notes=[])
    kapply(main)
    targets = [o["metadata"]["name"] for o in main if o["kind"] == "Pod"]
    # settle = the scheduler has decided on every target pod (Running, or tried and marked Unschedulable)
    wait_pods(lambda ps: all(ps.get(n, {}).get("status", {}).get("phase") == "Running" or unschedulable(ps.get(n, {}))
                             for n in targets), 150)
    lv = Live(nm)
    rows, notes, ok = [], [], True
    claims = {}
    for p in pods:
        pn = p["metadata"]["name"]
        want_devs = set()
        for ref in p["spec"]["resourceClaims"]:
            cn = lv.claim_name(pn, ref)
            res = lv.results(cn) if cn else []
            if cn:
                claims[cn] = res
            want_devs |= {r["device"] for r in res}
            if not res:
                rows.append(f"{pn}: {lv.phase(pn)}  claim {cn or '?'} not allocated  "
                            f"{lv.why(pn, 400 if sc['kind'] == 'negative' else 110)}")
                continue
            node = lv.node(res)
            rows.append(f"{pn}: {lv.phase(pn)} on {node} (claim {cn}): "
                        + ", ".join(f"{r['request']}={r['device']}@{lv.root(r)}" for r in res))
            if exp["nodes"] and node not in exp["nodes"]:
                ok = False; notes.append(f"{cn}: node {node} not in expected {sorted(exp['nodes'])}")
        if lv.phase(pn) == "Running":     # CDI injection: every container must see exactly the claim's devices
            ctrs = [c["name"] for c in p["spec"].get("initContainers", []) + p["spec"]["containers"]]
            for c in ctrs:
                got = env_devices(lv.env(pn, c))
                if got != want_devs:
                    ok = False; notes.append(f"{pn}/{c}: env shows {sorted(got)}, allocated {sorted(want_devs)}")
        elif pn in targets and not unschedulable(lv.pods.get(pn, {})):
            ok = False; notes.append(f"{pn}: neither Running nor Unschedulable (phase {lv.phase(pn)})")
    n_alloc = sum(bool(r) for r in claims.values())
    n_run = sum(lv.phase(n) == "Running" for n in names)
    if n_alloc != exp["alloc"]:
        ok = False; notes.append(f"allocated {n_alloc} claims, expected {exp['alloc']}")
    if n_run != exp["running"]:
        ok = False; notes.append(f"running pods {n_run}, expected {exp['running']}")
    bad = core_checks(sc, topo, lv, pods, claims) + gen_bad
    ok = ok and not bad
    notes += bad
    rows = gen_rows + rows
    if not keep:
        cleanup_test_objects()
    return dict(id=sc["id"], title=sc["title"], ok=ok,
                expected=f"{exp['alloc']}/{exp['claims']} allocated, {exp['running']} running",
                got=f"{n_alloc}/{exp['claims']} allocated, {n_run} running", rows=rows, notes=notes)


def run_taint(sc, topo, nm, keep=False):
    """Group B device taints. noschedule: taint first, then a tolerating and a non-tolerating claim.
    noexecute: two running pods, then the taint (non-tolerating pod must be evicted).
    toleration_seconds: running pod tolerating for N s, then the taint (evicted after ~N s, not before)."""
    objs = build_core(sc, topo)
    pre = [o for o in objs if o["metadata"]["labels"].get("lab-stage") == "pre"]
    main = [o for o in objs if o not in pre]
    b = sc["id"].lower()
    p0, p1 = f"p-{b}-0", f"p-{b}-1"
    phase = lambda ps, n: ps.get(n, {}).get("status", {}).get("phase", "Missing")
    cleanup_test_objects()
    kapply(pre)
    pre_pods = [o["metadata"]["name"] for o in pre if o["kind"] == "Pod"]
    if pre_pods:
        wait_pods(lambda ps: all(phase(ps, n) == "Running" for n in pre_pods), 150)
    else:
        time.sleep(5)   # let the scheduler's informer see the new DeviceTaintRule before claims arrive
    t0 = time.time()
    kapply(main)
    rows, notes, ok = [], [], True
    mode = sc["mode"]
    if mode == "noschedule":
        wait_pods(lambda ps: all(phase(ps, n) == "Running" or unschedulable(ps.get(n, {})) for n in (p0, p1)), 150)
        lv = Live(nm)
        rows.append(f"{p0} (no toleration): {lv.phase(p0)}  {lv.why(p0, 300)}")
        rows.append(f"{p1} (tolerates NoSchedule): {lv.phase(p1)} on {lv.node(lv.results(f'{b}-1'))}: "
                    + ", ".join(r["device"] for r in lv.results(f"{b}-1")))
        if not unschedulable(lv.pods.get(p0, {})) or lv.results(f"{b}-0"):
            ok = False; notes.append(f"{p0}: must stay unallocated and Unschedulable on a NoSchedule-tainted node")
        if lv.phase(p1) != "Running":
            ok = False; notes.append(f"{p1}: tolerating pod should run, phase {lv.phase(p1)}")
        got = f"untolerated {lv.phase(p0)}, tolerated {lv.phase(p1)}"
        expected = "untolerated Unschedulable, tolerated Running"
    elif mode == "noexecute":
        evicted = wait_pods(lambda ps: gone_or_evicted(ps.get(p0)), 90)
        t_ev = time.time() - t0
        time.sleep(5)
        lv = Live(nm)
        rows.append(f"{p0} (no toleration): " + (f"evicted after {t_ev:.0f}s" if evicted else f"NOT evicted, {lv.phase(p0)}"))
        rows.append(f"{p1} (tolerates NoExecute): {lv.phase(p1)}"
                    + (" (being deleted)" if gone_or_evicted(lv.pods.get(p1)) else ""))
        if not evicted:
            ok = False; notes.append(f"{p0}: expected eviction within 90s")
        if gone_or_evicted(lv.pods.get(p1)) or lv.phase(p1) != "Running":
            ok = False; notes.append(f"{p1}: tolerating pod should keep running")
        got = f"untolerated {'evicted' if evicted else 'running'}, tolerated {lv.phase(p1)}"
        expected = "untolerated evicted, tolerated Running"
    else:
        s = sc["seconds"]
        # The eviction clock starts at the taint's server-side timeAdded, so measure from that, not from our apply.
        added = kjson("get", "devicetaintrule", f"{b}-rule")["spec"]["taint"].get("timeAdded", "")
        t_ref = datetime.datetime.fromisoformat(added.replace("Z", "+00:00")).timestamp() if added else t0
        time.sleep(max(0, t_ref + s / 2 - time.time()))
        early = Live(nm)
        alive_mid = early.phase(p0) == "Running" and not gone_or_evicted(early.pods.get(p0))
        evicted = wait_pods(lambda ps: gone_or_evicted(ps.get(p0)), s + 60)
        t_ev, t_cli = time.time() - t_ref, time.time() - t0
        rows.append(f"taint timeAdded={added or '?'} (client sent it {t_ref - t0:+.2f}s from its own clock start)")
        rows.append(f"{p0} (tolerates NoExecute for {s}s): at {s / 2:.0f}s {'Running' if alive_mid else 'GONE'}; "
                    + (f"evicted {t_ev:.1f}s after timeAdded ({t_cli:.1f}s on client clock; 2s poll)"
                       if evicted else f"not evicted within {s + 60}s"))
        if not alive_mid:
            ok = False; notes.append(f"{p0}: evicted before tolerationSeconds={s} elapsed")
        if not evicted or not (s <= t_ev <= s + 45):
            ok = False; notes.append(f"{p0}: eviction {t_ev:.1f}s after timeAdded, expected between {s}s and {s + 45}s")
        got = f"alive at {s / 2:.0f}s: {alive_mid}, evicted {t_ev:.1f}s after taint" if evicted else "not evicted"
        expected = f"alive at {s / 2:.0f}s, evicted >= {s}s after taint"
    if not keep:
        cleanup_test_objects()
    return dict(id=sc["id"], title=sc["title"], ok=ok, expected=expected, got=got, rows=rows, notes=notes)


def run_score_demo(sc, topo, nm, keep=False):
    """Live scorer demo. 1) hold GPUs on one node; 2) job1 = generator claim (dra_default arm) or the scorer's
    pinned claim (scorer arms), from the LIVE inventory; 3) probe = a strict job that needs an intact root.
    Shows (a) the stock scheduler honours the scorer's pinned pick and (b) what the pick does to the next job."""
    b, arm = sc["id"].lower(), sc["arm"]
    objs = build_core(sc, topo)
    hold = [o for o in objs if o["metadata"]["labels"].get("lab-stage") == "pre"]
    phase = lambda ps, n: ps.get(n, {}).get("status", {}).get("phase", "Missing")
    settled = lambda n: (lambda ps: phase(ps, n) == "Running" or unschedulable(ps.get(n, {})))
    cleanup_test_objects()
    kapply(hold)
    wait_pods(lambda ps: phase(ps, f"p-{b}-hold") == "Running", 150)
    caps, inv = caps_live(), inventory_live(topo)
    top = None
    if arm == "dra_default":
        dev, rep = claimgen.compile_task(sc["task"], caps)
    else:
        ranked = SCORERS[arm].rank(inv, sc["task"], random.Random(0))
        top = ranked[0] if ranked else None
        dev, rep = enforce.scored_claim(sc["task"], ranked, caps, sc.get("k", 3))
    job1 = [claim_obj(f"{b}-job1", dev["requests"], dev.get("constraints")), mk_pod(f"p-{b}-job1", {"g": ("claim", f"{b}-job1")})]
    kapply(job1)
    wait_pods(settled(f"p-{b}-job1"), 150)
    d, _ = claimgen.compile_task(sc["probe"], caps)
    kapply([claim_obj(f"{b}-probe", d["requests"], d.get("constraints")), mk_pod(f"p-{b}-probe", {"g": ("claim", f"{b}-probe")})])
    wait_pods(settled(f"p-{b}-probe"), 150)
    lv = Live(nm)
    rows, notes, ok = [], [], True
    fmt = lambda res: ", ".join(f"{r['request']}={r['device']}@{lv.root(r)}" for r in res)
    rh, r1, rp = lv.results(f"{b}-hold"), lv.results(f"{b}-job1"), lv.results(f"{b}-probe")
    rows.append(f"hold: {lv.phase(f'p-{b}-hold')} on {lv.node(rh)}: {fmt(rh)}")
    rows.append(f"job1 claim alternatives: {rep['alternatives']}" + (f"; scorer top pick: {top.describe()}" if top else ""))
    rows.append(f"job1: {lv.phase(f'p-{b}-job1')} on {lv.node(r1)}: {fmt(r1)}")
    rows.append(f"probe (strict 4 GPU + NIC): {lv.phase(f'p-{b}-probe')}"
                + (f" on {lv.node(rp)}: {fmt(rp)}" if rp else f"  {lv.why(f'p-{b}-probe', 160)}"))
    if lv.phase(f"p-{b}-job1") != "Running":
        ok = False; notes.append("job1 did not run")
    else:
        got = env_devices(lv.env(f"p-{b}-job1", "c"))
        if got != {r["device"] for r in r1}:
            ok = False; notes.append(f"job1 env shows {sorted(got)}, allocated {sorted(r['device'] for r in r1)}")
    probe_ran = lv.phase(f"p-{b}-probe") == "Running"
    if top:   # scorer arm: the pinned pick must be honoured exactly, and the predicted probe outcome must hold
        gpus = sorted(r["device"] for r in r1 if r["request"].startswith("gpus"))
        honoured = lv.node(r1) == top.node and gpus == sorted(g.name for g in top.gpus) and \
            any(r["request"] == "gpus/pick1" for r in r1)
        rows.append(f"pinned pick honoured by the stock scheduler: {'YES' if honoured else 'NO'}")
        if not honoured:
            ok = False; notes.append("scheduler did not allocate the scorer's top pick (gpus/pick1)")
        exp = expect(sc, topo)
        if probe_ran != bool(exp["alloc"] == 3):
            ok = False; notes.append(f"probe {'ran' if probe_ran else 'stayed Pending'}, predicted the opposite")
    else:
        notes.append(f"INFO default DRA put job1 on {lv.node(r1)}; probe {'Running' if probe_ran else 'Pending'}")
    if not keep:
        cleanup_test_objects()
    expected = "job1 Running" if not top else f"job1 = pinned pick on {top.node}; probe {'Running' if expect(sc, topo)['alloc'] == 3 else 'Pending'}"
    return dict(id=sc["id"], title=sc["title"], ok=ok, expected=expected,
                got=f"job1 on {lv.node(r1)}; probe {'Running' if probe_ran else 'Pending'}", rows=rows, notes=notes)


def run_scenario(sc, topo, nm, keep=False):
    if sc["kind"] == "fragmentation":
        return run_fragmentation(sc, topo, nm, keep)
    if sc["kind"] == "score_demo":
        return run_score_demo(sc, topo, nm, keep)
    if sc["kind"] == "taint":
        return run_taint(sc, topo, nm, keep)
    if sc["kind"] in CORE_KINDS:
        return run_core(sc, topo, nm, keep)
    inv = {v: k for k, v in nm.items()}
    exp = expect(sc, topo)
    claims = build_claims(sc, topo)
    cleanup_test_objects()
    objs = []
    for c in claims:
        objs += [c, pod_obj("p-" + c["metadata"]["name"], c["metadata"]["name"])]
    kapply(objs)
    t0, settled = time.time(), None
    limit = 15 if exp["alloc"] == 0 else 150
    while time.time() - t0 < limit:
        time.sleep(2)
        pods = kjson("get", "pods", "-l", "lab=test")["items"]
        running = sum(p["status"].get("phase") == "Running" for p in pods)
        if exp["alloc"] and running >= exp["alloc"]:
            settled = settled or time.time()
            if exp["alloc"] == exp["claims"] or time.time() - settled >= 10:
                break
    pods = {p["metadata"]["name"]: p for p in kjson("get", "pods", "-l", "lab=test")["items"]}
    cls = {c["metadata"]["name"]: c for c in kjson("get", "resourceclaims", "-l", "lab=test")["items"]}
    live = live_slices()
    rows, notes, ok = [], [], True
    n_alloc = n_run = 0
    used = {}
    for c in claims:
        cn = c["metadata"]["name"]
        al = (cls[cn].get("status") or {}).get("allocation")
        pod = pods["p-" + cn]
        phase = pod["status"].get("phase", "Pending")
        res = al["devices"]["results"] if al else []
        n_alloc += bool(res)
        n_run += phase == "Running"
        picked = [(r["driver"], r["pool"], r["device"], r.get("request"), r.get("consumedCapacity") or {}) for r in res]
        info = [live.get((d, p, dev), {}) for d, p, dev, _, _ in picked]
        node = inv.get(picked[0][1], picked[0][1]) if picked else None
        if not res:
            msg = next((x.get("message", "") for x in pod["status"].get("conditions", []) if x["type"] == "PodScheduled"), "")
            rows.append(f"{cn}: Pending  {msg[:110]}")
            continue
        for d, p, dev, rq, cc in picked:
            used.setdefault((d, p, dev), []).append(cc)
        desc = ", ".join(f"{dev}@{i.get('root', '?')}" for (d, p, dev, _, _), i in zip(picked, info))
        cap = ""
        if sc["kind"] == "capacity_share":
            cap = " consumed " + "/".join(f"{k}={v}" for k, v in picked[0][4].items())
        rows.append(f"{cn}: {phase} on {node}: {desc}{cap}")
        # per-claim checks
        if exp["nodes"] and node not in exp["nodes"]:
            ok = False; notes.append(f"{cn}: node {node} not in expected {sorted(exp['nodes'])}")
        if sc["kind"] == "gpu_nic":
            gpus = [(x, i) for x, i in zip(picked, info) if x[3] == "gpus"]
            nics = [(x, i) for x, i in zip(picked, info) if x[3] == "nic"]
            if len(gpus) != sc["gpus"] or len(nics) != 1:
                ok = False; notes.append(f"{cn}: got {len(gpus)} GPUs / {len(nics)} NICs")
            roots = {i.get("root") for _, i in gpus + nics}
            if sc.get("info_only"):
                notes.append("INFO co-located on one root: " + ("yes" if len(roots) == 1 else "NO (plain first-fit ignores topology)"))
            elif len(roots) != 1:
                ok = False; notes.append(f"{cn}: devices span roots {sorted(map(str, roots))}")
        elif sc["kind"] == "partition_slice":
            for (d, p, dev, _, _), i in zip(picked, info):
                if "partition" not in dev or not (sc["min_gi"] <= (i.get("mem") or 0) <= sc["max_gi"]):
                    ok = False; notes.append(f"{cn}: {dev} is not a {sc['min_gi']}-{sc['max_gi']}Gi partition")
        elif sc["kind"] == "capacity_share":
            want = {"memory": f"{sc['claims_gi'][claims.index(c)]}Gi"}
            got = picked[0][4].get("memory")
            if qgi(got) != qgi(want["memory"]):
                ok = False; notes.append(f"{cn}: consumed memory {got} != requested {want['memory']}")
        # CDI / env injection (only meaningful once the pod runs)
        if phase == "Running":
            logs = kc("logs", "p-" + cn, check=False)
            inj = set(re.findall(r"^GPU_DEVICE_[A-Z0-9_]*=(gpu-[\w-]+)$", logs, re.M))
            gp = {dev for d, p, dev, _, _ in picked if dev.startswith("gpu-")}
            if inj != gp:
                ok = False; notes.append(f"{cn}: env injected {sorted(inj)} != allocated {sorted(gp)}")
    if n_alloc != exp["alloc"]:
        ok = False; notes.append(f"allocated {n_alloc}, expected {exp['alloc']}")
    if n_run != exp["alloc"]:
        ok = False; notes.append(f"running pods {n_run}, expected {exp['alloc']}")
    if sc["kind"] == "capacity_share":
        for key, lst in used.items():
            tot = sum(qgi(x.get("memory", 0)) or 0 for x in lst)
            if tot > GPU_MEM_GI:
                ok = False; notes.append(f"{key[2]} oversubscribed: {tot}Gi")
        shared = [k for k, v in used.items() if len(v) > 1]
        if shared:
            notes.append(f"INFO {len(used[shared[0]])} claims share {shared[0][2]} on {inv.get(shared[0][1])}")
    if not keep:
        cleanup_test_objects()
    return dict(id=sc["id"], title=sc["title"], ok=ok, expected=f"{exp['alloc']}/{exp['claims']} allocated",
                got=f"{n_alloc}/{exp['claims']} allocated, {n_run} running", rows=rows, notes=notes)


def cmd_test(a):
    need_tools("kubectl")
    topo, scs = load_topology(), load_scenarios()
    validate_scenarios(scs)
    if a.ids:
        want = {i.lower() for i in a.ids}
        scs = [s for s in scs if s["id"].lower() in want]
    d = slice_diff(topo)
    if d:
        die("cluster does not match topology.yaml (run: python3 topo.py apply)\n  " + "\n  ".join(d[:10]))
    nm = node_map()
    results = []
    for sc in scs:
        r = run_scenario(sc, topo, nm, a.keep)
        results.append(r)
        print(f"[{'PASS' if r['ok'] else 'FAIL'}] {r['id']}  {r['title']}")
        print(f"        expected {r['expected']} | got {r['got']}")
        for x in r["rows"]:
            print("        " + x)
        for x in r["notes"]:
            print("        * " + x)
    p = sum(r["ok"] for r in results)
    print(f"\n{p}/{len(results)} scenarios passed")
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    json.dump(results, open(os.path.join(HERE, "results", f"results-{stamp}.json"), "w"), indent=2)
    with open(os.path.join(HERE, "results", f"results-{stamp}.md"), "w") as f:
        f.write("| ID | Scenario | Expected | Got | Result |\n|---|---|---|---|---|\n")
        for r in results:
            f.write(f"| {r['id']} | {r['title']} | {r['expected']} | {r['got']} | {'PASS' if r['ok'] else 'FAIL'} |\n")
        f.write("\nPlacements:\n")
        for r in results:
            f.write(f"\n**{r['id']}**\n" + "".join(f"- {x}\n" for x in r["rows"] + r["notes"]))
    print(f"saved results/results-{stamp}.md and .json")
    sys.exit(0 if p == len(results) else 1)


def cmd_gen(a):
    """Task spec -> claim. Live discovery by default; --offline derives capabilities from topology.yaml."""
    raw = yaml.safe_load(open(a.task))
    task = raw.get("task", raw)
    caps = caps_offline(load_topology()) if a.offline else caps_live()
    devices, rep = claimgen.compile_task(task, caps)
    name = re.sub(r"[^a-z0-9-]", "-", str(task.get("name", "generated")).lower())
    print("# claimgen report: " + json.dumps(rep, sort_keys=True))
    print(yaml.safe_dump(claim_obj(name, devices["requests"], devices.get("constraints")), sort_keys=False))


def cmd_score(a):
    """Rank placements for a task with a scorer and print the enforcing claim (pinned picks + generator ladder)."""
    topo = load_topology()
    raw = yaml.safe_load(open(a.task))
    task = raw.get("task", raw)
    task.setdefault("gpus", 1)
    inv = Inventory.from_topology(topo) if a.offline else inventory_live(topo)
    caps = caps_offline(topo) if a.offline else caps_live()
    ranked = SCORERS[a.scorer].rank(inv, task, random.Random(0))
    print(f"# scorer {a.scorer}: {len(ranked)} ranked placements ({len(inv.used)} GPUs in use)")
    for i, p in enumerate(ranked[:a.k + 2]):
        print(f"#  {i + 1}. quality={quality(p):.2f} frag_penalty={frag_penalty(inv, p):.3f}  {p.describe()}")
    dev, rep = enforce.scored_claim(task, ranked, caps, a.k)
    if a.offline:
        print("# --offline: no uuids, so no pinned alternatives (generator ladder only)")
    print("# report: " + json.dumps(rep, sort_keys=True))
    name = re.sub(r"[^a-z0-9-]", "-", str(task.get("name", "scored")).lower())
    print(yaml.safe_dump(claim_obj(name, dev["requests"], dev.get("constraints")), sort_keys=False))


def cmd_explain(a):
    """Feasibility check (H2): per node and stage, why a claim can or cannot be allocated.
    Target = a scenario ID (replayed offline with its holds, every claim explained in order) or a claim YAML file
    (explained against the live cluster, or the empty topology with --offline)."""
    import explain
    topo_nodes = load_topology()
    sc = next((s for s in load_scenarios() if s["id"].lower() == a.target.lower()), None)
    if sc is not None:
        if not a.offline:
            die("a scenario ID is replayed offline (holds included): add --offline, or pass a claim YAML for a live check")
        reports = explain.explain_scenario(sc, topo_nodes)
    else:
        if not os.path.exists(a.target):
            die(f"{a.target}: neither a scenario ID nor a file")
        docs = [d for d in yaml.safe_load_all(open(a.target)) if d]
        ns = {d["metadata"]["name"]: d["metadata"].get("labels") or {} for d in docs if d.get("kind") == "Namespace"}
        inv = explain.offline_inventory(topo_nodes) if a.offline else explain.live_inventory(topo_nodes)
        claims = explain.claims_in(docs) or die(f"{a.target}: no ResourceClaim or ResourceClaimTemplate in the file")
        reports = [explain.explain(c, inv, ns_labels=ns) for c in claims]
    if a.json:
        print(json.dumps([explain.strip(r) for r in reports], indent=1))
    else:
        print("\n\n".join(explain.render(r) for r in reports))


def cmd_down(a):
    need_tools("kind")
    sh(["kind", "delete", "cluster", "--name", CLUSTER])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("plan").set_defaults(f=cmd_plan)
    sp.add_parser("selftest").set_defaults(f=cmd_selftest)
    u = sp.add_parser("up"); u.add_argument("--recreate", action="store_true"); u.set_defaults(f=cmd_up)
    sp.add_parser("apply").set_defaults(f=cmd_apply)
    sp.add_parser("status").set_defaults(f=cmd_status)
    s = sp.add_parser("show"); s.add_argument("id"); s.set_defaults(f=cmd_show)
    t = sp.add_parser("test"); t.add_argument("ids", nargs="*"); t.add_argument("--keep", action="store_true"); t.set_defaults(f=cmd_test)
    g = sp.add_parser("gen"); g.add_argument("task"); g.add_argument("--offline", action="store_true"); g.set_defaults(f=cmd_gen)
    c = sp.add_parser("score"); c.add_argument("task"); c.add_argument("--scorer", default="frag_aware", choices=sorted(SCORERS))
    c.add_argument("--k", type=int, default=3); c.add_argument("--offline", action="store_true"); c.set_defaults(f=cmd_score)
    x = sp.add_parser("explain"); x.add_argument("target", help="scenario ID (offline replay) or claim YAML")
    x.add_argument("--offline", action="store_true"); x.add_argument("--json", action="store_true"); x.set_defaults(f=cmd_explain)
    sp.add_parser("down").set_defaults(f=cmd_down)
    a = ap.parse_args()
    a.f(a)


if __name__ == "__main__":
    main()
