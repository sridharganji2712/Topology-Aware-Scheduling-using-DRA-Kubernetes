"""D+: expected completion time with a QUEUE-AWARE E[wait] (plan 07, FU5). Same decision rule as D (smallest
E[wait_k] + est * factor_k; wait with a timer if that tier is not feasible now); only E[wait_k] differs.

D's E[wait] only releases the running jobs, so it is optimistic when other jobs are queued ahead (deviation 14 of
docs/06). D+ replays, in time order on a copy of the inventory:
  - releases of the running jobs at their estimated end times, and
  - the queued jobs AHEAD of this one, in FIFO order: each takes frag_aware's placement in its first feasible tier as
    soon as one fits, and holds it for its estimated runtime x its factor;
E[wait_k] is the first replayed time at which tier k fits this job, capped at W_max. With no jobs ahead this is
exactly D's E[wait] (same release order, same checks). D itself is unchanged and stays a separate arm.
"""
import heapq

from scoring.inventory import quality

from .common import Place, Wait, best, factor, feasible_tiers, guarded, placements, tier_quality

NAME = "completion_q"


def expected_wait_q(inv, job, k, now, running, ahead, wmax, lam):
    """-> (E[wait_k], inventory at that moment or None if not feasible within wmax)."""
    sim = inv.copy()
    heap = [(end, p.describe(), i, p) for i, (end, p) in enumerate(running)]
    heapq.heapify(heap)
    pending, t, seq = list(ahead), now, len(heap)
    while True:
        for a in list(pending):                       # FIFO with backfill: every job ahead that fits takes its spot
            ks = feasible_tiers(sim, a)
            if ks:
                p = best(sim, a, ks[0], lam)
                sim.take(p)
                heapq.heappush(heap, (t + a["est"] * factor(a["c"], quality(p)), p.describe(), seq, p))
                seq += 1
                pending.remove(a)
        if placements(sim, job, k):
            return max(0.0, t - now), sim
        if not heap:
            return wmax, None
        end, _, _, p = heapq.heappop(heap)
        if end - now >= wmax:
            return wmax, None
        t = end
        sim.release(p)


def _decide(job, now, inv, running, cfg, feas, ahead=()):
    pick = None                                       # (expected completion, tier, E[wait])
    for k in range(len(job["tiers"])):
        e, at = expected_wait_q(inv, job, k, now, running, ahead, cfg.wmax, cfg.lam)
        if at is None:
            continue
        v = e + job["est"] * factor(job["c"], tier_quality(at, job, k, cfg.lam))
        if pick is None or v < pick[0] - 1e-12:
            pick = (v, k, e)
    if pick is None:
        return Wait(None)
    _, k, e = pick
    return Place(k) if k in feas else Wait(now + e)


_decide.wants_ahead = True
decide = guarded(_decide)
