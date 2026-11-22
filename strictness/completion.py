"""D: expected completion time (moldable-job view). Choose the tier with the smallest  E[wait_k] + est * factor_k.
If that tier is not feasible now, wait (timer at now + E[wait_k]).

Cirne & Berman (moldable job scheduling). Full-information comparison: needs the other jobs' runtime estimates.
"""
from .common import Place, Wait, expected_wait, factor, guarded, tier_quality

NAME = "completion"


def _decide(job, now, inv, running, cfg, feas):
    pick = None                                  # (expected completion, tier, E[wait])
    for k in range(len(job["tiers"])):
        e, at = expected_wait(inv, job, k, now, running, cfg.wmax)
        if at is None:
            continue
        v = e + job["est"] * factor(job["c"], tier_quality(at, job, k, cfg.lam))
        if pick is None or v < pick[0] - 1e-12:
            pick = (v, k, e)
    if pick is None:
        return Wait(None)
    _, k, e = pick
    return Place(k) if k in feas else Wait(now + e)


decide = guarded(_decide)
