"""Scoring policy: RANDOM FIT - sanity baseline: a uniformly random feasible placement (respects the task's
locality, nothing else)."""
from scorer import candidates

NAME = "random_fit"


def rank(inv, task, rng):
    c = candidates(inv, task)
    rng.shuffle(c)
    return c
