"""Scoring policy: FRAGMENTATION-AWARE (the main scorer): score = quality - LAMBDA * fragmentation_penalty.

fragmentation_penalty = share of the cluster's 'useful job shapes' (2 or 4 GPUs on one root, 8 on one node,
weighted) that this placement destroys. Idea related to Fragmentation Gradient Descent (Weng et al., USENIX ATC'23),
which scores GPU-sharing placements by the expected fragmentation they cause for the workload mix.
Unlike best_fit, it may accept a slightly worse topology to avoid breaking an intact group (trade-off set by LAMBDA).
"""
from scorer import candidates, frag_penalty, leftover, quality

NAME = "frag_aware"
LAMBDA = 0.5


def score(inv, p, lam=LAMBDA):
    return quality(p) - lam * frag_penalty(inv, p)


def rank(inv, task, rng, lam=LAMBDA):
    return sorted(candidates(inv, task),
                  key=lambda p: (-score(inv, p, lam), leftover(inv, p), p.node, [g.index for g in p.gpus]))
