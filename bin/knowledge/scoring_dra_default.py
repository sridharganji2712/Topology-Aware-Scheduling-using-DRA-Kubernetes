"""Scoring policy: DRA DEFAULT - what stock Kubernetes DRA does with the GENERATOR's claim (no external scorer).

Emulates two verified behaviours:
  - node choice: the scheduler prefers nodes that satisfy a higher firstAvailable alternative (score 8 - i,
    dynamicresources.go v1.37.0); among equally good nodes the choice is effectively arbitrary (S5x landed on
    n1, n2 or n3 across runs), so it is drawn at random here.
  - device choice inside the node: first fit in device order (S5x always took gpu-0, gpu-1). With the
    pcieRoot constraint the backtracking allocator ends on the first root, in device order, that fits.
"""
from scorer import Placement, candidates

NAME = "dra_default"


def first_fit_on_node(inv, task, node, same_root):
    free = inv.free(node)
    nics = [n for n in inv.nics if n.node == node]
    g, need_nic = task["gpus"], task.get("needs_nic", False)
    if not same_root:
        if len(free) < g or (need_nic and not nics):
            return None
        return Placement(node, free[:g], nics[0] if need_nic else None)
    seen = []
    for dev in free:                                   # roots in the order their first free device appears
        if dev.root in seen:
            continue
        seen.append(dev.root)
        on_root = [x for x in free if x.root == dev.root]
        nic = next((n for n in nics if n.root == dev.root), None)
        if len(on_root) >= g and (nic or not need_nic):
            return Placement(node, on_root[:g], nic if need_nic else None)
    return None


def rank(inv, task, rng):
    root_tier = candidates(inv, dict(task, locality="required"))
    if task.get("locality") == "required" or root_tier:   # best alternative the cluster can satisfy now
        nodes, same_root = sorted({p.node for p in root_tier}), True
    else:
        nodes, same_root = sorted({p.node for p in candidates(inv, task)}), False
    if not nodes:
        return []
    node = rng.choice(nodes)
    p = first_fit_on_node(inv, task, node, same_root)
    return [p] if p else []
