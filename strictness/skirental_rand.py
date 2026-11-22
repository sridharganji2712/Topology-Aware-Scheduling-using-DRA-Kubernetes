"""F_r: randomized ski-rental (plan 07, FU6). Like F, but the fall-back point is random:

    B = est * (factor_2 - factor_1)          (F's deterministic break-even threshold)
    x = B * ln(1 + (e - 1) * u),  u ~ U(0, 1) drawn once per job from a seeded RNG (job["u"], simulate.enrich)
    tier 1 if feasible; otherwise fall back once waited >= x (timer at arrived + x).

x has density proportional to e^(x/B) on [0, B]: the standard randomized ski-rental rule, e/(e - 1) ~ 1.58-competitive
in expectation (F is 2-competitive), with mean threshold B / (e - 1) ~ 0.58 B, so it waits less than F on average,
which helps when runtimes are overestimated. Same guards as every policy (required -> tier 1 only; W_max).
"""
import math

from scoring.inventory import quality

from .common import EPS, Place, Wait, best, guarded
from .skirental import threshold

NAME = "skirental_rand"


def rand_threshold(b, u):
    """Inverse CDF of the density e^(x/B) / (B (e - 1)) on [0, B]."""
    return b * math.log(1.0 + (math.e - 1.0) * u)


def _decide(job, now, inv, running, cfg, feas):
    if 0 in feas:
        return Place(0)
    waited, timers = now - job["arrived"], []
    for j in range(1, len(job["tiers"])):
        b = best(inv, job, j, cfg.lam) if j in feas else None
        q2 = quality(b) if b else job["q_ref"][j]
        x = rand_threshold(threshold(job["est"], job["c"], job["q_ref"][0], q2), job["u"])
        if waited >= x - EPS:
            if j in feas:
                return Place(j)
        else:
            timers.append(job["arrived"] + x)
    return Wait(min(timers)) if timers else Wait(None)


decide = guarded(_decide)
