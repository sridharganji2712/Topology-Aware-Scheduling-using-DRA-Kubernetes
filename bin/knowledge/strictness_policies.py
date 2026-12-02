"""STRICTNESS POLICIES (H4): wait for the better topology tier, or fall back now?  All policies in one file.

Merged from the lab's strictness/ package (common.py, estimate.py and the seven policy modules); logic unchanged.

  A   immediate       best tier feasible now                                   (baseline: today's behaviour)
  B   delay           tier 1, or the best feasible tier once waited >= D       (Zaharia et al. 2010; Slurm --switches)
  C   expected_wait   max score_k - alpha * E[wait_k]                          (weighted sum, for comparison)
  D   completion      min E[wait_k] + est * factor_k                           (moldable jobs, full information)
  D+  completion_q    D with a queue-aware E[wait] (jobs ahead replayed)       (FU5)
  F   skirental       fall back once waited >= est * (factor_2 - factor_1)     (break-even, own estimate only)
  F_r skirental_rand  F with a random threshold B ln(1 + (e-1) u)              (FU6, e/(e-1)-competitive)
  E   learned / RL    not implemented: no training data

Every policy has the same interface

    decide(job, now, inv, running, cfg[, ahead]) -> Place(tier) | Wait(until)

  job      dict: gpus, needs_nic, locality, tiers (["root", "node"] | ["root"] | ["node"]), arrived, est, c, q_ref
           (and u for F_r)
  inv      scorer.Inventory (current free/used GPUs)
  running  [(estimated end time, Placement)] of the running jobs (estimates, not the true end times)
  cfg      Cfg (W_max, D, alpha, lambda)
  ahead    queued jobs before this one (FIFO); used only by D+

Place(k) means "allocate now on tier k" (scoring_frag_aware then picks the placement inside tier k). Wait(until) means
"re-decide at `until`" (a timer); Wait(None) means "re-decide at the next arrival/completion".

POLICIES = {name: object with .NAME and .decide} - the same shape as the lab's strictness.POLICIES.
"""
import heapq
import math
import statistics
import types
from collections import deque
from dataclasses import dataclass

import scoring_frag_aware as frag_aware
from scorer import candidates, quality

# =================================================================================================== shared pieces
# Communication fraction per class: actual_runtime = base * ((1 - c) + c / q)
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
    """Simulator job type -> class: NIC -> io_heavy; multi-GPU without NIC -> training; 1 GPU -> generic."""
    if needs_nic:
        return "io_heavy"
    return "training" if gpus > 1 else "generic"


def tier_task(job, k):
    """The scorer task that describes tier k: root = one PCIe root (GPUs + NIC), node = anywhere on a node."""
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
    """Tier ladder like the claim generator's: required -> [root]; multi-GPU or NIC -> [root, node]; 1 GPU -> [node].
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
    """Wrap a policy with the guards every arm shares:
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
                raise AssertionError(f"{fn.__name__}: Place({d.tier}) on an infeasible tier")
            return d
        if feas:
            cap = job["arrived"] + cfg.wmax
            return Wait(cap if d.until is None else min(d.until, cap))
        return d
    decide.__name__ = getattr(fn, "__name__", "decide")
    return decide


# =================================================================================================== runtime estimation
# New job's runtime, first available of: 1. annotation (user's expected runtime) 2. history median of the last k = 5
# completed runs with the same key (namespace, job name or image, GPUs) 3. class default.
# Running job's remaining time, first available of: 1. progress p -> elapsed * (1 - p) / p  2. est - elapsed (while
# elapsed < est)  3. heavy tail -> elapsed.  Simulator noise: est = base * lognormal(0, sigma) * bias (seeded).
# Reference for history-based predictions: Tsafrir, Etsion, Feitelson, IEEE TPDS 2007.
ANNOTATION = "lab.example.com/expected-runtime"
CLASS_DEFAULT = {"training": 45.0, "io_heavy": 40.0, "inference": 25.0, "generic": 30.0}
HISTORY_K = 5


def history_key(namespace, name=None, image=None, gpus=1):
    """(namespace, job name or image, GPU count)."""
    return (namespace or "default", name or image or "", int(gpus))


class History:
    """Completed runtimes per key; median of the last k."""

    def __init__(self, k=HISTORY_K):
        self.k = k
        self.runs = {}

    def record(self, key, runtime):
        self.runs.setdefault(key, deque(maxlen=self.k)).append(float(runtime))

    def median(self, key):
        r = self.runs.get(key)
        return statistics.median(r) if r else None


def estimate_new(job, history=None):
    """-> (runtime estimate, source). job: dict with optional annotations, namespace, name, image, gpus, cls."""
    ann = (job.get("annotations") or {}).get(ANNOTATION)
    if ann is not None:
        try:
            v = float(ann)
            if v > 0:
                return v, "annotation"
        except (TypeError, ValueError):
            pass                                   # unusable annotation: fall through to the next level
    if history is not None:
        m = history.median(history_key(job.get("namespace"), job.get("name"), job.get("image"), job.get("gpus", 1)))
        if m is not None:
            return m, "history"
    return CLASS_DEFAULT.get(job.get("cls", "generic"), CLASS_DEFAULT["generic"]), "class_default"


def remaining(est, elapsed, progress=None):
    """-> (remaining time, source) of a running job."""
    if progress is not None and 0 < progress < 1:
        return elapsed * (1 - progress) / progress, "progress"
    if elapsed < est:
        return est - elapsed, "estimate"
    return elapsed, "heavy_tail"


def noisy(base, rng, sigma=0.0, bias=1.0):
    """Simulated user estimate: base * lognormal(0, sigma) * bias."""
    return base * rng.lognormvariate(0.0, sigma) * bias


# =================================================================================================== A: immediate
def _decide_immediate(job, now, inv, running, cfg, feas):
    """A: best tier feasible now (today's behaviour: DRA firstAvailable, Kueue 'preferred')."""
    return Place(feas[0]) if feas else Wait(None)


# =================================================================================================== B: delay
def _decide_delay(job, now, inv, running, cfg, feas):
    """B(D): tier 1 if feasible; otherwise wait until waited >= D, then the best feasible tier.
    Zaharia et al., 'Delay Scheduling', EuroSys 2010; Slurm `--switches=N@max-time` is the production precedent."""
    if 0 in feas:
        return Place(0)
    if not feas:
        return Wait(None)                       # nothing fits: the next completion re-triggers the decision
    if now - job["arrived"] >= cfg.delay - EPS:
        return Place(feas[0])
    return Wait(job["arrived"] + cfg.delay)


# =================================================================================================== C: expected-wait score
def _decide_expected_wait(job, now, inv, running, cfg, feas):
    """C: choose the tier with the best score_k - alpha * E[wait_k] (score_k = frag_aware score of the tier's best
    placement at the moment the tier is expected to become feasible). If that tier is not feasible now, wait.
    The weighted-sum alternative: alpha has no physical meaning, which is the weakness D and F avoid."""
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


# =================================================================================================== D: completion time
def _decide_completion(job, now, inv, running, cfg, feas):
    """D: choose the tier with the smallest E[wait_k] + est * factor_k; if that tier is not feasible now, wait
    (timer at now + E[wait_k]). Cirne & Berman (moldable jobs). Needs the other jobs' runtime estimates."""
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


# =================================================================================================== D+: queue-aware D
def expected_wait_q(inv, job, k, now, running, ahead, wmax, lam):
    """D+'s E[wait_k]: replays, in time order on a copy of the inventory, the running jobs' releases at their
    estimated end times AND the queued jobs ahead (FIFO, each takes frag_aware's placement in its first feasible tier
    as soon as one fits and holds it for est x factor). With no jobs ahead this equals D's E[wait].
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


def _decide_completion_q(job, now, inv, running, cfg, feas, ahead=()):
    """D+: same rule as D (smallest E[wait_k] + est * factor_k), with the queue-aware E[wait]."""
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


_decide_completion_q.wants_ahead = True


# =================================================================================================== F: ski-rental
def threshold(est, c, q1, q2):
    """F's break-even wait: est * (factor_2 - factor_1), never negative."""
    return max(0.0, est * (factor(c, q2) - factor(c, q1)))


def _decide_skirental(job, now, inv, running, cfg, feas):
    """F: tier 1 if feasible; otherwise fall back to tier j once waited >= est * (factor_j - factor_1), with a timer for
    that moment. Deterministic ski-rental break-even (2-competitive): waiting is 'renting', falling back is 'buying'
    a slower run. Needs only the job's OWN runtime estimate."""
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


# =================================================================================================== F_r: randomized ski-rental
def rand_threshold(b, u):
    """Inverse CDF of the density e^(x/B) / (B (e - 1)) on [0, B]: x = B ln(1 + (e - 1) u)."""
    return b * math.log(1.0 + (math.e - 1.0) * u)


def _decide_skirental_rand(job, now, inv, running, cfg, feas):
    """F_r: like F, but the fall-back point is random, x = B ln(1 + (e-1) u), u ~ U(0,1) once per job (job["u"]).
    e/(e-1) ~ 1.58-competitive in expectation; mean threshold ~0.58 B, so it waits less than F on average."""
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


# =================================================================================================== registry
def _policy(name, fn):
    return types.SimpleNamespace(NAME=name, decide=guarded(fn))


POLICIES = {p.NAME: p for p in (
    _policy("immediate", _decide_immediate),           # A
    _policy("delay", _decide_delay),                   # B
    _policy("expected_wait", _decide_expected_wait),   # C
    _policy("completion", _decide_completion),         # D
    _policy("skirental", _decide_skirental),           # F
    _policy("completion_q", _decide_completion_q),     # D+
    _policy("skirental_rand", _decide_skirental_rand), # F_r
)}
