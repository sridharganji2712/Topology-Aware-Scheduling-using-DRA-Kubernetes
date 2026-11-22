"""F: ski-rental threshold (main proposed policy). Tier 1 if feasible; otherwise fall back to tier j once
waited >= est * (factor_j - factor_1), with a timer for that moment.

Deterministic break-even rule of the classic online ski-rental problem (2-competitive): waiting is "renting",
falling back is "buying" a slower run whose extra cost is est * (factor_j - factor_1). It needs only the job's OWN
runtime estimate, not the other jobs' (unlike C and D).
"""
from scoring.inventory import quality

from .common import EPS, Place, Wait, best, factor, guarded

NAME = "skirental"


def threshold(est, c, q1, q2):
    """Break-even wait: est * (factor_2 - factor_1), never negative."""
    return max(0.0, est * (factor(c, q2) - factor(c, q1)))


def _decide(job, now, inv, running, cfg, feas):
    if 0 in feas:
        return Place(0)
    waited, timers = now - job["arrived"], []
    for j in range(1, len(job["tiers"])):
        b = best(inv, job, j, cfg.lam) if j in feas else None
        q2 = quality(b) if b else job["q_ref"][j]          # tier-j quality: now if feasible, else the reference
        th = threshold(job["est"], job["c"], job["q_ref"][0], q2)
        if waited >= th - EPS:
            if j in feas:
                return Place(j)
        else:
            timers.append(job["arrived"] + th)
    return Wait(min(timers)) if timers else Wait(None)


decide = guarded(_decide)
