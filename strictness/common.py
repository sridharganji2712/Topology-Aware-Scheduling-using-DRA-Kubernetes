"""Simulator-side shared pieces of the strictness experiments: decision types, settings, job setup.

The policies themselves (immediate.py = A, completion.py = B, completion_q.py = C) are self-contained and do NOT
import this module. This module serves the simulator (simulate.py) and the tests:

  Place / Wait     decision types; compare equal to the same-named types defined in every policy file
  is_place/is_wait type checks that work for a decision from any policy file
  Cfg              the settings every policy reads: wmax (starvation cap) and lam (frag_aware weight)
  factor           performance model: actual_runtime = base * ((1 - c) + c / q)
  C_BY_CLASS       communication fraction c per class
  job_class, make_tiers, ref_quality, tier_task, placements, best, feasible_tiers
                   job setup (class, tier ladder, reference qualities) and placement inside a tier

Policy interface (every policy file):  decide(job, now, inv, running, cfg, ahead=()) -> Place(tier) | Wait(until)
  job      dict: gpus, needs_nic, locality, tiers (["root", "node"] | ["root"] | ["node"]), arrived, est, c, q_ref
  inv      scoring.inventory.Inventory (current free/used GPUs)
  running  [(estimated end time, Placement)] of the running jobs (estimates, not the true end times)
  cfg      Cfg (W_max, lambda)

Place(k) means "allocate now on tier k" (frag_aware then picks the placement inside tier k). Wait(until) means
"re-decide at `until`" (a timer); Wait(None) means "re-decide at the next arrival/completion".
"""
from dataclasses import dataclass

from scoring import frag_aware
from scoring.inventory import candidates, quality

# Communication fraction per class (plan §3): actual_runtime = base * ((1 - c) + c / q)
C_BY_CLASS = {"training": 0.4, "io_heavy": 0.3, "inference": 0.1, "generic": 0.0}
EPS = 1e-9


@dataclass(frozen=True, eq=False)
class Place:
    """Allocate now on tier `tier`. Equal to any Place with the same tier, from whichever file it comes."""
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


def is_place(d):
    """True for a Place decision from any policy file."""
    return type(d).__name__ == "Place"


def is_wait(d):
    """True for a Wait decision from any policy file."""
    return type(d).__name__ == "Wait"


@dataclass
class Cfg:
    wmax: float = 120.0                 # starvation cap: a preferred job takes its best feasible tier once waited >= wmax
    lam: float = frag_aware.LAMBDA      # frag_aware weight for the placement inside a tier
    cap_k: float = None                 # policy E only: break-even multiplier (None = the file's CAP_K)
    scorer: str = "frag_aware"          # simulator only: who picks the placement inside the chosen tier
                                        # (frag_aware | dra_default = stock DRA first fit | best_fit = tightest root)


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
