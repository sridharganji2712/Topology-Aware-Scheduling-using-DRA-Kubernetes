"""B(D): delay scheduling. Tier 1 if feasible; otherwise wait until waited >= D, then the best feasible tier.

Zaharia et al., "Delay Scheduling", EuroSys 2010; Slurm `--switches=N@max-time` is the production precedent. Baseline.
"""
from .common import EPS, Place, Wait, guarded

NAME = "delay"


def _decide(job, now, inv, running, cfg, feas):
    if 0 in feas:
        return Place(0)
    if not feas:
        return Wait(None)                       # nothing fits: the next completion re-triggers the decision
    if now - job["arrived"] >= cfg.delay - EPS:
        return Place(feas[0])
    return Wait(job["arrived"] + cfg.delay)


decide = guarded(_decide)
