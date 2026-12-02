"""Strictness policy E: COMPLETION_Q_CAP (policy C with a break-even cap on voluntary waiting).

Rule: decide exactly like policy C (smallest queue-aware E[wait_k] + est * factor_k; wait with a timer if that tier is
not feasible now). If C says WAIT although the job's fallback tier is feasible, wait only while

    waited < k * est * (factor(c, q1_now) - factor(c, q_ref0))

i.e. while the time already lost is below k times what falling back would cost in extra runtime (q1_now: quality of
frag_aware's best fallback placement now; q_ref0: reference quality of the best tier). Past that point it falls back.
The timer is set to the break-even moment, so the cap is applied even if no other event happens.

Why: the clairvoyant oracle (results/headroom-20261128-193845.md) beat C mostly by falling back SOONER, and C is worse
than A on p95 JCT at medium load (E1). The idea is the ski-rental break-even (the removed policy F), used here only as
a cap on top of C, not as the rule itself. k is tuned on check seeds 500000+ only (tune_wait_cap.py), never on 0-49.

Self-contained: everything it needs is in this file (the shared block below is identical in every policy file, except
that expected_wait here is policy C's queue-aware version).
Interface (same in every policy file):  decide(job, now, inv, running, cfg, ahead=()) -> Place(tier) | Wait(until)
  job      dict: gpus, needs_nic, locality, tiers, arrived, est, c, q_ref
  inv      scoring.inventory.Inventory (current free/used GPUs)
  running  [(estimated end time, Placement)] of the running jobs
  cfg      object with .wmax (starvation cap), .lam (frag_aware weight) and optionally .cap_k (None = CAP_K)
  ahead    queued jobs before this one (FIFO)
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
# Policy E
# ==================================================================================================================
NAME = "completion_q_cap"
ID = "E"                                     # arm label in tables and reports
OLD_LABEL = "E"                             # new on 2026-11-29 (no older label)

CAP_K = 1.0                                  # break-even multiplier; set from tune_wait_cap.py (check seeds only)


def break_even(job, inv, cfg):
    """k * est * (extra slowdown of falling back now). <= 0 means falling back costs nothing extra."""
    k = CAP_K if getattr(cfg, "cap_k", None) is None else cfg.cap_k
    p1 = best(inv, job, 1, cfg.lam)
    q1 = quality(p1) if p1 else job["q_ref"][1]
    return k * job["est"] * (factor(job["c"], q1) - factor(job["c"], job["q_ref"][0]))


def _decide(job, now, inv, running, cfg, feas, ahead=()):
    """E: policy C's choice, but a voluntary wait for tier 0 stops at the break-even point."""
    pick = None                                  # (expected completion, tier, E[wait]) -- policy C, unchanged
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
    if k in feas:
        return Place(k)
    # C waits for tier k. Cap it when the job could fall back now (2-tier ladder, tier 1 feasible).
    if len(job["tiers"]) == 2 and 1 in feas:
        limit = job["arrived"] + max(0.0, break_even(job, inv, cfg))
        if now >= limit - EPS:
            return Place(1)
        return Wait(min(now + e, limit))
    return Wait(now + e)


_decide.wants_ahead = True                       # guarded() passes the queued jobs ahead to this rule


decide = guarded(_decide)
