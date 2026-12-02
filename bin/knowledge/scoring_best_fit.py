"""Scoring policy: BEST FIT - topology quality first, then best fit (bin packing): among equally good placements,
use the root(s) with the fewest free GPUs left over, so large intact roots stay available for large jobs.
"""
from scorer import candidates, leftover, quality

NAME = "best_fit"


def rank(inv, task, rng):
    return sorted(candidates(inv, task),
                  key=lambda p: (-quality(p), leftover(inv, p), p.node, [g.index for g in p.gpus]))
