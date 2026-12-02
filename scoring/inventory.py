"""Shared model for all scorers: device inventory, candidate placements, quality and fragmentation.

A *placement* is one concrete choice of devices for a task on one node: a set of free GPUs plus (optionally) a NIC.
Scorers only RANK the candidate placements; feasibility is decided here, the same way DRA would:
  - locality "required": every GPU (and the NIC, if needed) on one PCIe root  (the generator's matchAttribute)
  - locality "preferred": any free GPUs on one node (a claim's devices always share a node)
NICs are shareable (100G each, many claims) in this lab, so they are not consumed; only GPUs are.
"""
import contextlib
import itertools
import os

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
COST = yaml.safe_load(open(os.path.join(HERE, "cost_table.yaml")))
PERF_MODEL_COST = COST.pop("perf_model", {})     # overrides for simulate.py --perf-model on (see cost_table.yaml)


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
        # per-node indexes (same order as self.gpus / self.nics), so free() and nics_on() do not scan the cluster
        self._gpus_by_node, self._nics_by_node = {}, {}
        for g in self.gpus:
            self._gpus_by_node.setdefault(g.node, []).append(g)
        for n in self.nics:
            self._nics_by_node.setdefault(n.node, []).append(n)

    def copy(self):
        """A copy with its own `used` set; the device lists and indexes never change, so they are shared."""
        c = Inventory.__new__(Inventory)
        c.gpus, c.nics, c.nodes = self.gpus, self.nics, self.nodes
        c._gpus_by_node, c._nics_by_node = self._gpus_by_node, self._nics_by_node
        c.used = set(self.used)
        return c

    def free(self, node):
        return [g for g in self._gpus_by_node.get(node, ()) if (node, g.name) not in self.used]

    def nics_on(self, node):
        return self._nics_by_node.get(node, [])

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
        nics = inv.nics_on(node)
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


def node_capacity(free):
    """capacity() of ONE node, given its free GPUs (an integer)."""
    per_root = {}
    for g in free:
        per_root[g.root] = per_root.get(g.root, 0) + 1
    c = 0
    for (scope, k), w in FRAG_SHAPES.items():
        c += w * (len(free) // k if scope == "node" else sum(v // k for v in per_root.values()))
    return c


def capacity(inv):
    """How many 'useful' job shapes the free GPUs can still host (weighted). Higher = less fragmented."""
    return sum(node_capacity(inv.free(node)) for node in inv.nodes)


def frag_penalty(inv, p, before=None):
    """Share (0..1) of the cluster's remaining useful capacity that this placement destroys (0 = harmless).
    A placement only changes its own node, and capacity is an integer sum over nodes, so only that node is recounted
    (exactly the same value as recounting the whole cluster). `before` = capacity(inv), if the caller has it."""
    if before is None:
        before = capacity(inv)
    if not before:
        return 0.0
    free = inv.free(p.node)
    taken = {g.name for g in p.gpus}
    after_node = node_capacity([g for g in free if g.name not in taken])
    return (node_capacity(free) - after_node) / before


def leftover(inv, p):
    """Free GPUs left on the roots this placement touches (best-fit wants this small)."""
    touched = p.gpu_roots
    return sum(1 for g in inv.free(p.node) if g.root in touched) - len(p.gpus)
