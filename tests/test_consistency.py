"""FU4: explain.py and scoring/inventory.py must agree on the plain nodes (n1-n3).

1. Both models list the same GPUs and NICs with the same pcieRoot on the empty cluster.
2. Over >= 500 seeded random states (holds of 0-8 GPUs per node) and random claims (1/2/4/5/8 GPUs, with or without a
   NIC, required or preferred), the per-node feasibility verdict is the same:
     inventory.py: some candidate placement on that node      explain.py: the node is feasible
   required = all GPUs (and the NIC) on one PCIe root = matchAttribute pcieRoot over [gpus(, nic)].
"""
import random

import explain
import topo
from scoring.inventory import Inventory, candidates

TOPO = topo.load_topology()
PLAIN = [n for n in TOPO.values() if n.mode == "plain"]
PLAIN_IDS = [n.id for n in PLAIN]
N_STATES, CLAIMS_PER_STATE, SEED = 500, 3, 20261122


def test_plain_nodes_are_n1_n3():
    assert PLAIN_IDS == ["n1", "n2", "n3"]


def test_same_devices_and_roots_on_empty_cluster():
    inv, ex = Inventory.from_topology(TOPO), explain.offline_inventory(TOPO)
    gpu_drv = {n.gpu_driver for n in PLAIN}
    nic_drv = {n.nic_driver for n in PLAIN}
    assert sorted((g.node, g.name, g.root) for g in inv.gpus) == \
        sorted((d.node, d.name, d.attrs[topo.PCIE]) for d in ex.devices if d.driver in gpu_drv)
    assert sorted((x.node, x.name, x.root) for x in inv.nics) == \
        sorted((d.node, d.name, d.attrs[topo.PCIE]) for d in ex.devices if d.driver in nic_drv)


def claim_for(task):
    reqs = [{"name": "gpus", "exactly": {"deviceClassName": "topo-gpu", "count": task["gpus"]}}]
    if task["needs_nic"]:
        reqs.append({"name": "nic", "exactly": {"deviceClassName": "topo-nic", "count": 1}})
    cons = None
    if task["locality"] == "required":
        cons = [{"requests": ["gpus", "nic"] if task["needs_nic"] else ["gpus"], "matchAttribute": topo.PCIE}]
    return topo.claim_obj("fu4", reqs, cons)


def random_states():
    rng = random.Random(SEED)
    base_i, base_e = Inventory.from_topology(TOPO), explain.offline_inventory(TOPO)
    for _ in range(N_STATES):
        used = set()
        for n in PLAIN:
            names = [g.name for g in base_i.gpus if g.node == n.id]
            used |= {(n.id, x) for x in rng.sample(names, min(rng.randint(0, 8), len(names)))}
        inv_i = Inventory(base_i.gpus, base_i.nics, used)
        inv_e = base_e.copy()
        for node, name in sorted(used):
            d = next(x for x in inv_e.on_node(node) if x.name == name)
            inv_e.allocs.append({"driver": d.driver, "device": d.name, "consumed": {}, "admin": False, "node": node})
        tasks = [{"gpus": rng.choice([1, 2, 4, 5, 8]), "needs_nic": rng.random() < 0.5,
                  "locality": rng.choice(["required", "preferred"])} for _ in range(CLAIMS_PER_STATE)]
        yield inv_i, inv_e, tasks


def test_random_states_agree():
    checked, disagree, mix = 0, [], set()
    for inv_i, inv_e, tasks in random_states():
        for task in tasks:
            by_inv = {n: False for n in PLAIN_IDS}
            for p in candidates(inv_i, task):
                by_inv[p.node] = True
            rep = explain.explain(claim_for(task), inv_e, nodes=PLAIN_IDS)
            for n in PLAIN_IDS:
                checked += 1
                mix.add((task["locality"], task["needs_nic"], by_inv[n]))
                if rep["nodes"][n]["feasible"] != by_inv[n]:
                    disagree.append((task, n, sorted(inv_i.used), rep["nodes"][n]))
    assert checked == N_STATES * CLAIMS_PER_STATE * len(PLAIN_IDS)
    assert len(mix) == 8, mix          # every (locality, NIC) combination seen both feasible and infeasible
    assert not disagree, disagree[:3]
