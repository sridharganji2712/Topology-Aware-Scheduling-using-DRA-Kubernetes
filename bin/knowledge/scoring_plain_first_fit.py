"""Scoring policy: PLAIN FIRST FIT - baseline without the claim generator (H1 baseline).

A plain claim ('N GPUs [+ a NIC]', no topology constraint at all). This is what S5x measured live (split roots in
4 of 6 runs). Any node with enough free GPUs, first fit in device order. A task's locality requirement is ignored,
because the plain claim cannot express it.
"""
from scoring_dra_default import first_fit_on_node

NAME = "plain_first_fit"


def rank(inv, task, rng):
    need_nic = task.get("needs_nic", False)
    nodes = [n for n in inv.nodes if len(inv.free(n)) >= task["gpus"]
             and (not need_nic or any(x.node == n for x in inv.nics))]
    if not nodes:
        return []
    p = first_fit_on_node(inv, task, rng.choice(nodes), same_root=False)
    return [p] if p else []
