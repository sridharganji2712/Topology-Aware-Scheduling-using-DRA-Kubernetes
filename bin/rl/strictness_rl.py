"""Strictness policy D: RL (learned wait-or-fall-back, plan 11; plan 11 called it "E").

Rule: in the DILEMMA state only (a preferred job with a 2-tier ladder whose best tier is infeasible now, the worse tier
feasible, and waited < W_max) a learned agent chooses FALL_BACK (Place(1) now) or WAIT (re-decide after DELTA time
units, or at the next arrival/completion, whichever comes first). Every other state has the fixed answer every policy
gives: tier 0 feasible -> Place(0); nothing feasible -> Wait(None); W_max reached -> best feasible tier (guarded).

Two ways to build decide():
  make_decide(choose)   evaluation / scripted agents: choose(job, now, inv, running, cfg, ahead) -> FALL_BACK | WAIT
  train_decide          training: returns an Ask in the dilemma, so simulate.run_policy_steps() pauses and the agent
                        (the gym environment, plan 11 P3) sends the action back. Ask.fall_back / Ask.wait are exactly
                        what make_decide() returns for that action, so training and evaluation see the same rule.

Not registered in strictness.POLICIES yet (it needs a trained model; registered in plan 11 P5). The model itself and
the observation features live in the RL code paths (P3/P4), so this file needs no RL packages.

Self-contained: everything it needs is in this file (the shared block below is identical in every policy file).
Interface (same in every policy file):  decide(job, now, inv, running, cfg, ahead=()) -> Place(tier) | Wait(until)
  job      dict: gpus, needs_nic, locality, tiers, arrived, est, c, q_ref
  inv      scoring.inventory.Inventory (current free/used GPUs)
  running  [(estimated end time, Placement)] of the running jobs
  cfg      object with .wmax (starvation cap) and .lam (frag_aware weight)
  ahead    queued jobs before this one (FIFO); passed on to choose() (RL features)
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
# Policy D
# ==================================================================================================================
NAME = "rl"
ID = "D"                                     # arm label in tables and reports
OLD_LABEL = "E"                             # its name in plan 11 (written before the 2026-11-28 re-ID)

FALL_BACK, WAIT = 0, 1                       # the agent's actions (gymnasium Discrete(2))
DELTA = 5.0                                  # plan 11 D3: WAIT re-decides after at most DELTA time units


def is_dilemma(job, now, cfg, feas):
    """The only state where strictness policies differ (see the module docstring)."""
    return len(job["tiers"]) == 2 and feas == [1] and now - job["arrived"] < cfg.wmax - EPS


def act(action, job, now, cfg):
    """The decision an action stands for. WAIT is capped at arrived + W_max, exactly as guarded() caps a wait."""
    if action == FALL_BACK:
        return Place(1)
    if action == WAIT:
        return Wait(min(now + DELTA, job["arrived"] + cfg.wmax))
    raise ValueError(f"unknown action {action!r}")


@dataclass(frozen=True)
class Ask:
    """Training only: 'ask the agent'. simulate.run_policy_steps() pauses on it, gets an action and continues with
    fall_back or wait (both already capped and checked like any other decision)."""
    fall_back: Place
    wait: Wait
    FALL_BACK = FALL_BACK
    WAIT = WAIT


def make_decide(choose):
    """A decide() that asks choose(job, now, inv, running, cfg, ahead) -> FALL_BACK | WAIT in the dilemma state."""
    def _decide(job, now, inv, running, cfg, feas, ahead=()):
        if 0 in feas:
            return Place(0)
        if not feas:
            return Wait(None)
        if is_dilemma(job, now, cfg, feas):
            return act(choose(job, now, inv, running, cfg, ahead), job, now, cfg)
        return Place(feas[0])                    # not reached: guarded() already placed a job at W_max
    _decide.wants_ahead = True
    return guarded(_decide)


def _never(*_):
    raise AssertionError("train_decide intercepts every dilemma before choose() is reached")


_fixed = make_decide(_never)                     # the fixed answers outside the dilemma


def train_decide(job, now, inv, running, cfg, ahead=()):
    """Training: an Ask in the dilemma state (the simulator pauses), the fixed answers everywhere else."""
    feas = feasible_tiers(inv, job)
    if is_dilemma(job, now, cfg, feas):
        return Ask(fall_back=act(FALL_BACK, job, now, cfg), wait=act(WAIT, job, now, cfg))
    return _fixed(job, now, inv, running, cfg, ahead)


# ------------------------------------------------------------------------------------------------------------------
# Option 1 (2026-11-29): OVERRIDE a base policy (policy C). Wherever the base policy would WAIT although the job could
# fall back now (2-tier ladder, tier 1 feasible, waited < W_max), the agent chooses FOLLOW (keep the base policy's
# Wait, timer included) or FALL_BACK (Place(1) now). Everywhere else the base policy decides. An agent that always
# follows IS the base policy. The base decide() is passed in by the caller, so this file stays self-contained.
# ------------------------------------------------------------------------------------------------------------------
FOLLOW = WAIT                                    # action 1: follow the base policy's wait


def override_point(job, now, inv, cfg, base_decision):
    """True where the agent is asked: the base policy waits although tier 1 is feasible and W_max is not reached."""
    return (type(base_decision).__name__ == "Wait" and len(job["tiers"]) == 2 and 1 in feasible_tiers(inv, job)
            and now - job["arrived"] < cfg.wmax - EPS)


def make_override_decide(base, choose):
    """Evaluation: choose(job, now, inv, running, cfg, ahead, base_wait) -> FALL_BACK | FOLLOW at override points."""
    def decide(job, now, inv, running, cfg, ahead=()):
        d = base(job, now, inv, running, cfg, ahead)
        if override_point(job, now, inv, cfg, d) and choose(job, now, inv, running, cfg, ahead, d) == FALL_BACK:
            return Place(1)
        return d
    return decide


def override_train_decide(base):
    """Training: an Ask at override points (fall_back = Place(1), wait = the base policy's own Wait)."""
    def decide(job, now, inv, running, cfg, ahead=()):
        d = base(job, now, inv, running, cfg, ahead)
        if override_point(job, now, inv, cfg, d):
            return Ask(fall_back=Place(1), wait=d)
        return d
    return decide
