"""Sanity baseline: a uniformly random feasible placement (respects the task's locality, nothing else)."""
from .inventory import candidates

NAME = "random_fit"


def rank(inv, task, rng):
    c = candidates(inv, task)
    rng.shuffle(c)
    return c
