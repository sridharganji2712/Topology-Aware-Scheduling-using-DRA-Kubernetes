"""SCORER: the shared placement model + enforcement on the stock scheduler (Gap 2).

Merged from the lab's scoring/inventory.py, scoring/cost_table.yaml and scoring/enforce.py (logic unchanged).
The six scoring policies that RANK placements live in their own files: scoring_<name>.py; all_scorers() loads them.

Part 1 - model.  A *placement* is one concrete choice of devices for a task on one node: a set of free GPUs plus
(optionally) a NIC. Scorers only RANK candidate placements; feasibility is decided here, the same way DRA would:
  - locality "required": every GPU (and the NIC, if needed) on one PCIe root  (the generator's matchAttribute)
  - locality "preferred": any free GPUs on one node (a claim's devices always share a node)
NICs are shareable (100G each, many claims) in this lab, so they are not consumed; only GPUs are.

Part 2 - enforcement.  The stock scheduler is made to use the scorer's pick through the claim itself:
  - CEL cannot see device.name, but can pin exact GPUs by the published uuid attribute (driver name = node here)
  - at most 8 firstAvailable alternatives
  - the scheduler adds (8 - position) to a node's score for the alternative it can satisfy -> the node holding the
    scorer's top pick is preferred; if those GPUs were taken meanwhile, the claim falls through to the next pick,
    and finally to the generator's own ladder (root -> node), so hard requirements never change.
"""
import contextlib
import copy
import itertools

import claim_generator

# ------------------------------------------------------------------------------------------- cost table
# Relative path bandwidths used to rank placements (GB/s, ILLUSTRATIVE). Only the ORDER matters for the scorers
# (nvlink > same PCIe root > crossing roots). Replace with values measured on real GPUs (e.g. NVIDIA nvbandwidth or
# the CUDA sample p2pBandwidthLatencyTest) before claiming speedups.
COST = {
    "gpu_gpu": {"nvlink": 300, "same_root": 25, "cross_root": 10},
    "gpu_nic": {"same_root": 25, "cross_root": 10},
}
# Overrides used ONLY by the simulator with --perf-model on (strictness experiments); the values above stay the
# default, so every earlier result is unchanged. GPU-NIC across PCIe roots = 0.65 x same root: Red Hat Developer
# (2026-10-28), "How DRA can improve performance of distributed LLM inference workloads with RDMA and SR-IOV":
# aligned 194.6 Gbit/s vs same-NUMA different-root 127.1 Gbit/s (A100 + ConnectX-6), 127.1 / 194.6 = 0.65.
# GPU-GPU values are not changed and remain illustrative.
PERF_MODEL_COST = {"gpu_nic": {"cross_root": 16.25}}


@contextlib.contextmanager
def cost_overrides(over):
    """Temporarily update COST (e.g. with PERF_MODEL_COST); restores the original values afterwards."""
    saved = {k: dict(COST[k]) for k in over}
    for k, v in over.items():
        COST[k].update(v)
    try:
        yield
    finally:
        for k, v in saved.items():
            COST[k].clear()
            COST[k].update(v)


# Job shapes we want the cluster to stay able to host: k GPUs on one root (2, 4) or k on one node (8), with weights.
FRAG_SHAPES = {("root", 2): 1, ("root", 4): 2, ("node", 8): 4}


# ------------------------------------------------------------------------------------------- devices, placements
class Gpu:
    __slots__ = ("node", "name", "root", "index", "driver", "uuid")

    def __init__(self, node, name, root, index, driver="", uuid=""):
        self.node, self.name, self.root, self.index, self.driver, self.uuid = node, name, root, index, driver, uuid

    def __repr__(self):
        return f"{self.name}@{self.root}"


class Nic:
    __slots__ = ("node", "name", "root", "driver")

    def __init__(self, node, name, root, driver=""):
        self.node, self.name, self.root, self.driver = node, name, root, driver


class Placement:
    def __init__(self, node, gpus, nic):
        self.node, self.gpus, self.nic = node, tuple(gpus), nic

    @property
    def gpu_roots(self):
        return {g.root for g in self.gpus}

    @property
    def roots_spanned(self):
        return len(self.gpu_roots)

    @property
    def nic_aligned(self):
        return self.nic is not None and self.gpu_roots == {self.nic.root}

    def describe(self):
        nic = f" + {self.nic.name}@{self.nic.root}" if self.nic else ""
        return f"{self.node}: " + ", ".join(repr(g) for g in self.gpus) + nic


class Inventory:
    """GPUs/NICs of the plain (whole-GPU) nodes and which GPUs are in use."""

    def __init__(self, gpus, nics, used=()):
        self.gpus = sorted(gpus, key=lambda g: (g.node, g.index))
        self.nics = sorted(nics, key=lambda n: (n.node, n.name))
        self.used = set(used)                      # {(node, gpu name)}
        self.nodes = sorted({g.node for g in self.gpus})

    def copy(self):
        return Inventory(self.gpus, self.nics, self.used)

    def free(self, node):
        return [g for g in self.gpus if g.node == node and (node, g.name) not in self.used]

    def take(self, p):
        self.used |= {(g.node, g.name) for g in p.gpus}

    def release(self, p):
        self.used -= {(g.node, g.name) for g in p.gpus}

    @classmethod
    def from_topology(cls, topo):
        """Offline: from topo.py's Node objects (plain nodes only)."""
        gpus, nics = [], []
        for n in topo.values():
            if n.mode != "plain":
                continue
            for dev, root, _, _ in n.gpus():
                gpus.append(Gpu(n.id, dev, root, int(dev.split("-")[1]), n.gpu_driver))
            for dev, root in n.nics():
                nics.append(Nic(n.id, dev, root, n.nic_driver))
        return cls(gpus, nics)


# ------------------------------------------------------------------------------------------- candidates and metrics
def distributions(total, caps):
    """All ways to take `total` GPUs from roots with `caps` free GPUs each."""
    if not caps:
        return [()] if total == 0 else []
    out = []
    for k in range(min(total, caps[0]), -1, -1):
        out += [(k,) + rest for rest in distributions(total - k, caps[1:])]
    return out


def candidates(inv, task):
    """Every distinct feasible placement (GPUs within a root are interchangeable, so take the lowest-index free ones)."""
    g_need, need_nic = task["gpus"], task.get("needs_nic", False)
    strict = task.get("locality") == "required"
    out = []
    for node in inv.nodes:
        free = inv.free(node)
        if len(free) < g_need:
            continue
        nics = [n for n in inv.nics if n.node == node]
        if need_nic and not nics:
            continue
        by_root = {}
        for g in free:
            by_root.setdefault(g.root, []).append(g)
        roots = list(by_root)
        nic_opts = list({n.root: n for n in nics}.values()) if need_nic else [None]
        for dist in distributions(g_need, [len(by_root[r]) for r in roots]):
            gs = [g for r, k in zip(roots, dist) for g in by_root[r][:k]]
            for nic in nic_opts:
                p = Placement(node, gs, nic)
                if strict and (p.roots_spanned != 1 or (need_nic and not p.nic_aligned)):
                    continue
                out.append(p)
    return out


def quality(p):
    """Bottleneck bandwidth of the placement, normalised to [0, 1] (1 = every path inside one PCIe root)."""
    bws = [COST["gpu_gpu"]["same_root" if a.root == b.root else "cross_root"] for a, b in itertools.combinations(p.gpus, 2)]
    if p.nic:
        bws += [COST["gpu_nic"]["same_root" if g.root == p.nic.root else "cross_root"] for g in p.gpus]
    if not bws:
        return 1.0
    return min(bws) / max(COST["gpu_gpu"]["same_root"], COST["gpu_nic"]["same_root"])


def capacity(inv):
    """How many 'useful' job shapes the free GPUs can still host (weighted). Higher = less fragmented."""
    c = 0
    for node in inv.nodes:
        free = inv.free(node)
        per_root = {}
        for g in free:
            per_root[g.root] = per_root.get(g.root, 0) + 1
        for (scope, k), w in FRAG_SHAPES.items():
            c += w * (len(free) // k if scope == "node" else sum(v // k for v in per_root.values()))
    return c


def frag_penalty(inv, p):
    """Share (0..1) of the cluster's remaining useful capacity that this placement destroys (0 = harmless)."""
    before = capacity(inv)
    if not before:
        return 0.0
    after = inv.copy()
    after.take(p)
    return (before - capacity(after)) / before


def leftover(inv, p):
    """Free GPUs left on the roots this placement touches (best-fit wants this small)."""
    touched = p.gpu_roots
    return sum(1 for g in inv.free(p.node) if g.root in touched) - len(p.gpus)


# ------------------------------------------------------------------------------------------- enforcement
MAX_ALTS = 8


def pinned_alternative(name, p, body):
    drv = p.gpus[0].driver
    uuids = ", ".join(f'"{g.uuid}"' for g in p.gpus)
    alt = dict(copy.deepcopy(body), name=name, count=len(p.gpus))
    alt["selectors"] = [{"cel": {"expression": f'device.driver == "{drv}" && device.attributes["{drv}"].uuid in [{uuids}]'}}]
    return alt


def scored_claim(task, ranked, caps, k=3):
    """-> (spec.devices, report). ranked: placements best first (from any scorer)."""
    devices, rep = claim_generator.compile_task(dict(task, locality=task.get("locality", "preferred")), caps)
    req = devices["requests"][0]
    cons = devices.get("constraints", [])
    if "exactly" in req:                         # single-step claim -> make it a one-entry ladder
        step = rep["alternatives"][0]
        req = {"name": req["name"], "firstAvailable": [dict(name=step, **req["exactly"])]}
        cons = [dict(c, requests=[f"{req['name']}/{step}" if r == req["name"] else r for r in c["requests"]]) for c in cons]
    ladder = req["firstAvailable"]
    body = {key: v for key, v in ladder[0].items() if key not in ("name", "selectors", "count")}
    pins = [p for p in ranked if all(g.uuid for g in p.gpus)][:max(0, min(k, MAX_ALTS - len(ladder)))]
    alts = [pinned_alternative(f"pick{i + 1}", p, body) for i, p in enumerate(pins)]
    for i, p in enumerate(pins):
        if p.nic is not None and p.nic_aligned:   # tie the shared NIC to the pinned GPUs' root
            cons.append({"requests": [f"{req['name']}/pick{i + 1}", "nic"], "matchAttribute": claim_generator.PCIE})
    out = dict(devices, requests=[{"name": req["name"], "firstAvailable": alts + ladder}] + devices["requests"][1:])
    if cons:
        out["constraints"] = cons
    rep["alternatives"] = [a["name"] for a in alts] + rep["alternatives"]
    rep["pinned"] = [p.describe() for p in pins]
    return out, rep


# ------------------------------------------------------------------------------------------- registry
def all_scorers():
    """{name: module} of the six scoring policies (each module has NAME and rank(inv, task, rng))."""
    import scoring_best_fit, scoring_dra_default, scoring_frag_aware, scoring_plain_first_fit, \
        scoring_random_fit, scoring_topology_first
    mods = (scoring_plain_first_fit, scoring_dra_default, scoring_random_fit, scoring_topology_first,
            scoring_best_fit, scoring_frag_aware)
    return {m.NAME: m for m in mods}
