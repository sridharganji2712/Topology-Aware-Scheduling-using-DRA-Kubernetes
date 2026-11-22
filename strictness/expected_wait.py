"""C: expected-wait score. Choose the tier with the best  score_k - alpha * E[wait_k],  where score_k is the frag_aware
score of the tier's best placement (at the moment the tier is expected to become feasible). If that tier is not
feasible now, wait (timer at now + E[wait_k]).

Included as the weighted-sum alternative: alpha has no physical meaning, which is the weakness D and F avoid.
"""
from scoring import frag_aware

from .common import Place, Wait, best, expected_wait, guarded

NAME = "expected_wait"


def _decide(job, now, inv, running, cfg, feas):
    pick = None                                  # (value, tier, E[wait])
    for k in range(len(job["tiers"])):
        e, at = expected_wait(inv, job, k, now, running, cfg.wmax)
        if at is None:
            continue
        v = frag_aware.score(at, best(at, job, k, cfg.lam), cfg.lam) - cfg.alpha * e
        if pick is None or v > pick[0] + 1e-12:
            pick = (v, k, e)
    if pick is None:
        return Wait(None)
    _, k, e = pick
    return Place(k) if k in feas else Wait(now + e)


decide = guarded(_decide)
