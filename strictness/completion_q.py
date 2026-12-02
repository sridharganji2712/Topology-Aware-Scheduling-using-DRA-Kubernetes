"""Strictness policy C: COMPLETION_Q (queue-aware expected completion time; headline policy). Was "D+" in docs/08 and
the 2026-11-22 results.

Rule: the same as policy B (smallest E[wait_k] + est * factor_k; wait with a timer if that tier is not feasible now),
but E[wait_k] also replays the jobs QUEUED AHEAD of this one, so it is not falsely short when others are waiting.
Needs the running and queued jobs' runtime estimates.

Self-contained: everything it needs is in this file (the shared block below is identical in every policy file, except
that expected_wait here is the queue-aware version).
Interface (same in every policy file):  decide(job, now, inv, running, cfg, ahead=()) -> Place(tier) | Wait(until)
  job      dict: gpus, needs_nic, locality, tiers, arrived, est, c, q_ref
  inv      scoring.inventory.Inventory (current free/used GPUs)
  running  [(estimated end time, Placement)] of the running jobs
  cfg      object with .wmax (starvation cap) and .lam (frag_aware weight)
  ahead    queued jobs before this one (FIFO); used only by this policy
"""

# ==================================================================================================================
# Shared block: word-for-word the same in every policy file (immediate.py, completion.py, completion_q.py), so each
# file is self-contained and all of them expose the same function names. Only `expected_wait` differs in policy C
# (queue-aware); everything else here is identical.
# ==================================================================================================================
import heapq                                    # used by policy C's queue-aware expected_wait
from dataclasses import dataclass

from scoring import frag_aware                  # the scorer that picks the placement inside a tier
from scoring.inventory import candidates, quality

EPS = 1e-9


@dataclass(frozen=True, eq=False)
class Place:
    """Allocate now on tier `tier` (0 = best tier). Compares equal to any Place with the same tier, whichever policy
    file (or strictness.common) defined it, so decisions from different files can be compared directly."""
    tier: int

    def __eq__(self, other):
        return type(other).__name__ == "Place" and other.tier == self.tier

    def __hash__(self):
        return hash(("Place", self.tier))


@dataclass(frozen=True, eq=False)
class Wait:
    """Re-decide at `until` (a timer); until=None means at the next arrival/completion."""
    until: float = None

    def __eq__(self, other):
        return type(other).__name__ == "Wait" and other.until == self.until

    def __hash__(self):
        return hash(("Wait", self.until))


def factor(c, q):
    """Slowdown of a placement with quality q for a job with communication fraction c (1 = ideal):
    actual_runtime = base * ((1 - c) + c / q)."""
    if q <= 0:
        raise ValueError("quality must be > 0")
    return (1.0 - c) + c / q


def tier_task(job, k):
    """The scorer task that describes tier k: root = one PCIe root (GPUs + NIC), node = anywhere on a node."""
    return {"gpus": job["gpus"], "needs_nic": job["needs_nic"],
            "locality": "required" if job["tiers"][k] == "root" else "preferred"}


def placements(inv, job, k):
    """Every feasible placement of tier k on the current inventory."""
    return candidates(inv, tier_task(job, k))


def best(inv, job, k, lam=frag_aware.LAMBDA):
    """frag_aware's top placement inside tier k (None if the tier is infeasible on inv)."""
    r = frag_aware.rank(inv, tier_task(job, k), None, lam)
    return r[0] if r else None


def feasible_tiers(inv, job):
    """Indices of the job's tiers that have at least one placement right now."""
    return [k for k in range(len(job["tiers"])) if placements(inv, job, k)]


def expected_wait(inv, job, k, now, running, wmax, ahead=(), lam=frag_aware.LAMBDA):
    """Policy C's QUEUE-AWARE E[wait_k]. Replays, in time order on a copy of the inventory:
      - releases of the running jobs at their estimated end times, and
      - the queued jobs AHEAD of this one, in FIFO order: each takes frag_aware's placement in its first feasible tier
        as soon as one fits, and holds it for its estimated runtime x its factor;
    E[wait_k] is the first replayed time at which tier k fits this job, capped at wmax. With no jobs ahead this
    equals policy B's expected_wait (same release order, same checks).
    -> (E[wait_k], inventory at that moment or None if not feasible within wmax)."""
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


def tier_quality(inv_at, job, k, lam=frag_aware.LAMBDA):
    """Quality of frag_aware's best tier-k placement on inv_at (the job's reference quality if unknown)."""
    if inv_at is None:
        return job["q_ref"][k]
    b = best(inv_at, job, k, lam)
    return quality(b) if b else job["q_ref"][k]


def guarded(fn):
    """Wrap the decision rule with the guards every policy shares:
      - required jobs only have tier 0 (their ladder is ["root"]), so they can only wait, never fall back;
      - starvation cap: once waited >= cfg.wmax, take the best feasible tier;
      - a rule that waits although a tier is feasible gets a timer at arrived + cfg.wmax at the latest, so the cap
        is actually applied even if no other event happens.
    cfg: any object with .wmax and .lam (the simulator passes strictness.common.Cfg)."""
    def decide(job, now, inv, running, cfg, ahead=()):
        feas = feasible_tiers(inv, job)
        waited = now - job["arrived"]
        if feas and waited >= cfg.wmax - EPS:
            return Place(feas[0])
        # `ahead` (queued jobs before this one, FIFO) is passed only to rules that ask for it (policy C)
        d = fn(job, now, inv, running, cfg, feas, ahead) if getattr(fn, "wants_ahead", False) else \
            fn(job, now, inv, running, cfg, feas)
        if isinstance(d, Place):
            if d.tier not in feas:
                raise AssertionError(f"{NAME}: Place({d.tier}) on an infeasible tier")
            return d
        if feas:
            cap = job["arrived"] + cfg.wmax
            return Wait(cap if d.until is None else min(d.until, cap))
        return d
    decide.__name__ = "decide"
    return decide


# ==================================================================================================================
# Policy C
# ==================================================================================================================
NAME = "completion_q"
ID = "C"                                     # arm label in tables and reports
OLD_LABEL = "D+"                             # its label in docs/06, docs/08 and results up to 2026-11-22


def _decide(job, now, inv, running, cfg, feas, ahead=()):
    """C: smallest E[wait_k] + est * factor_k with the queue-aware E[wait]; wait if that tier is not feasible now."""
    pick = None                                  # (expected completion, tier, E[wait])
    for k in range(len(job["tiers"])):
        e, at = expected_wait(inv, job, k, now, running, cfg.wmax, ahead, cfg.lam)
        if at is None:
            continue
        v = e + job["est"] * factor(job["c"], tier_quality(at, job, k, cfg.lam))
        if pick is None or v < pick[0] - 1e-12:
            pick = (v, k, e)
    if pick is None:
        return Wait(None)
    _, k, e = pick
    return Place(k) if k in feas else Wait(now + e)


_decide.wants_ahead = True                       # guarded() passes the queued jobs ahead to this rule


decide = guarded(_decide)
