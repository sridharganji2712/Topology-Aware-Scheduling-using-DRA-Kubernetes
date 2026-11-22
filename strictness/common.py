"""Shared pieces of the strictness policies (H4): decisions, tiers, performance model, expected wait, guards.

Every policy has the same interface

    decide(job, now, inv, running, cfg) -> Place(tier) | Wait(until)

  job      dict: gpus, needs_nic, locality, tiers (["root", "node"] | ["root"] | ["node"]), arrived, est, c, q_ref
  inv      scoring.inventory.Inventory (current free/used GPUs)
  running  [(estimated end time, Placement)] of the running jobs (estimates, not the true end times)
  cfg      Cfg (W_max, D, alpha, lambda)

Place(k) means "allocate now on tier k" (frag_aware then picks the placement inside tier k). Wait(until) means
"re-decide at `until`" (a timer); Wait(None) means "re-decide at the next arrival/completion".
"""
from dataclasses import dataclass

from scoring import frag_aware
from scoring.inventory import candidates, quality

# Communication fraction per class (plan §3): actual_runtime = base * ((1 - c) + c / q)
C_BY_CLASS = {"training": 0.4, "io_heavy": 0.3, "inference": 0.1, "generic": 0.0}
EPS = 1e-9


@dataclass(frozen=True)
class Place:
    tier: int


@dataclass(frozen=True)
class Wait:
    until: float = None


@dataclass
class Cfg:
    wmax: float = 120.0                 # starvation cap: a preferred job takes its best feasible tier once waited >= wmax
    delay: float = 10.0                 # policy B
    alpha: float = 0.01                 # policy C
    lam: float = frag_aware.LAMBDA      # frag_aware weight for the placement inside a tier


def factor(c, q):
    """Slowdown of a placement with quality q for a job with communication fraction c (1 = ideal)."""
    if q <= 0:
        raise ValueError("quality must be > 0")
    return (1.0 - c) + c / q


def job_class(gpus, needs_nic):
    """Simulator job type -> class (plan §3): NIC -> io_heavy; multi-GPU without NIC -> training; 1 GPU -> generic."""
    if needs_nic:
        return "io_heavy"
    return "training" if gpus > 1 else "generic"


def tier_task(job, k):
    """The scoring.inventory task that describes tier k: root = one PCIe root (GPUs + NIC), node = anywhere on a node."""
    return {"gpus": job["gpus"], "needs_nic": job["needs_nic"],
            "locality": "required" if job["tiers"][k] == "root" else "preferred"}


def placements(inv, job, k):
    return candidates(inv, tier_task(job, k))


def best(inv, job, k, lam=frag_aware.LAMBDA):
    """frag_aware's top placement inside tier k (None if the tier is infeasible on inv)."""
    r = frag_aware.rank(inv, tier_task(job, k), None, lam)
    return r[0] if r else None


def feasible_tiers(inv, job):
    return [k for k in range(len(job["tiers"])) if placements(inv, job, k)]


def make_tiers(gpus, needs_nic, locality, inv0):
    """Tier ladder like claimgen's: required -> [root]; multi-GPU or NIC -> [root, node]; 1 GPU -> [node].
    A tier no placement can ever satisfy (even on the empty cluster, e.g. root for 8 GPUs) is dropped, the way
    firstAvailable skips an alternative that cannot fit; the last tier is always kept."""
    multi = gpus > 1 or needs_nic
    tiers = ["root"] if locality == "required" else (["root", "node"] if multi else ["node"])
    job = {"gpus": gpus, "needs_nic": needs_nic, "tiers": tiers}
    kept = [t for k, t in enumerate(tiers) if placements(inv0, job, k)]
    return kept or tiers[-1:]


def ref_quality(job, inv0):
    """Per tier: the best quality of a placement that belongs to this tier but to no earlier tier, on the empty
    cluster. Used when a tier's real placement is not known yet (tier infeasible now)."""
    out, earlier = [], set()
    for k in range(len(job["tiers"])):
        ps = [p for p in placements(inv0, job, k) if p.describe() not in earlier]
        out.append(max((quality(p) for p in ps), default=1.0))
        earlier |= {p.describe() for p in placements(inv0, job, k)}
    return out


def expected_wait(inv, job, k, now, running, wmax):
    """E[wait_k]: 0 if tier k is feasible now; otherwise release the running jobs' GPUs in order of their ESTIMATED
    end times (into a copy of the inventory) until tier k becomes feasible. Capped at wmax.
    -> (E[wait_k], inventory at that moment, or None if not feasible within wmax)."""
    if placements(inv, job, k):
        return 0.0, inv
    sim = inv.copy()
    for end, p in sorted(running, key=lambda x: (x[0], x[1].describe())):
        if end - now >= wmax:
            break
        sim.release(p)
        if placements(sim, job, k):
            return max(0.0, end - now), sim
    return wmax, None


def tier_quality(inv_at, job, k, lam=frag_aware.LAMBDA):
    """Quality of frag_aware's best tier-k placement on inv_at (the reference quality if unknown)."""
    if inv_at is None:
        return job["q_ref"][k]
    b = best(inv_at, job, k, lam)
    return quality(b) if b else job["q_ref"][k]


def guarded(fn):
    """Wrap a policy with the guards every arm shares (plan §2.1):
      - required jobs only have tier 1 (their ladder is ["root"]), so they can only wait, never fall back;
      - starvation cap: once waited >= W_max, take the best feasible tier;
      - a policy that waits although a tier is feasible gets a timer at arrived + W_max at the latest, so the cap
        is actually applied even if no other event happens."""
    def decide(job, now, inv, running, cfg, ahead=()):
        feas = feasible_tiers(inv, job)
        waited = now - job["arrived"]
        if feas and waited >= cfg.wmax - EPS:
            return Place(feas[0])
        # `ahead` (queued jobs before this one, FIFO) is passed only to policies that ask for it (D+)
        d = fn(job, now, inv, running, cfg, feas, ahead) if getattr(fn, "wants_ahead", False) else \
            fn(job, now, inv, running, cfg, feas)
        if isinstance(d, Place):
            if d.tier not in feas:
                raise AssertionError(f"{fn.__module__}: Place({d.tier}) on an infeasible tier")
            return d
        if feas:
            cap = job["arrived"] + cfg.wmax
            return Wait(cap if d.until is None else min(d.until, cap))
        return d
    decide.__name__ = getattr(fn, "__name__", "decide")
    decide.__module__ = getattr(fn, "__module__", __name__)
    return decide
