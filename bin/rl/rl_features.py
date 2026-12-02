"""Observation features of the RL strictness policy D (plan 11 D5). Pure Python, no RL packages.

observe() uses ONLY the arguments every decide() gets (job, now, inv, running, cfg, ahead), so the gym environment
(training, rl_env.py) and the policy's decide() (evaluation, plan 11 P5) compute exactly the same observation.

  #   name            meaning                                                                  scaled by
  0   gpus            GPUs the job asks for                                                    / 8
  1   needs_nic       1 if it needs a NIC on the same root                                     -
  2   est             its estimated runtime (on the ideal placement)                           / 60
  3   c               communication fraction (how much a worse placement slows it)            / 0.5
  4   waited          time waited so far                                                       / W_max
  5   q_ref0          reference quality of tier 0 (root) on the empty cluster                  -
  6   q_ref1          reference quality of tier 1 (node)                                       -
  7   q1_now          quality of frag_aware's best tier-1 placement right now                  -
  8   fb_cost         extra runtime if it falls back now: est * (factor(q1_now) - factor(q_ref0)) / 60
  9   ewait0          C's queue-aware E[wait] for tier 0, capped at W_max (0 if use_ewait off) / W_max
  10  ewait0_ok       1 if tier 0 is expected to free up within W_max (0 if use_ewait off)    -
  11  free_frac       free GPUs / all GPUs                                                     -
  12  max_root_free   most free GPUs on any one PCIe root                                      / 4
  13  ahead           jobs queued ahead of this one                                            / 10
  14  running         running jobs                                                             / 20
  15  next_end        time until the next running job is expected to end                       / 60

Every value is clipped to [LOW, HIGH]. ewait0 is the expensive one (it replays the queue like policy C); the P6
ablation trains without it (use_ewait=False keeps the vector length and zeroes features 9 and 10).
"""
from strictness import completion_q
from strictness.rl import best, factor
from scoring.inventory import quality

FEATURES = ["gpus", "needs_nic", "est", "c", "waited", "q_ref0", "q_ref1", "q1_now", "fb_cost", "ewait0", "ewait0_ok",
            "free_frac", "max_root_free", "ahead", "running", "next_end"]
LOW, HIGH = -1.0, 4.0


def observe(job, now, inv, running, cfg, ahead, use_ewait=True):
    """-> list of len(FEATURES) floats. Called only in the dilemma state (tier 0 infeasible, tier 1 feasible)."""
    p1 = best(inv, job, 1, cfg.lam)
    q1 = quality(p1) if p1 else job["q_ref"][1]
    fb_cost = job["est"] * (factor(job["c"], q1) - factor(job["c"], job["q_ref"][0]))
    if use_ewait:
        e0, at = completion_q.expected_wait(inv, job, 0, now, running, cfg.wmax, ahead, cfg.lam)
        ew, ew_ok = e0 / cfg.wmax, float(at is not None)
    else:
        ew, ew_ok = 0.0, 0.0
    free = [g for g in inv.gpus if (g.node, g.name) not in inv.used]
    per_root = {}
    for g in free:
        per_root[(g.node, g.root)] = per_root.get((g.node, g.root), 0) + 1
    next_end = min((max(0.0, end - now) for end, _ in running), default=0.0)
    v = [job["gpus"] / 8, float(job["needs_nic"]), job["est"] / 60, job["c"] / 0.5, (now - job["arrived"]) / cfg.wmax,
         job["q_ref"][0], job["q_ref"][1], q1, fb_cost / 60, ew, ew_ok,
         len(free) / len(inv.gpus), max(per_root.values(), default=0) / 4, len(ahead) / 10, len(running) / 20,
         next_end / 60]
    return [min(HIGH, max(LOW, x)) for x in v]


# Option 1 (override C): the same 16 features + how long the base policy plans to wait.
FEATURES_OVERRIDE = FEATURES + ["base_wait"]      # 16  base_wait  (base Wait.until - now) / W_max; 1 if open-ended


def observe_override(job, now, inv, running, cfg, ahead, base_wait):
    until = getattr(base_wait, "until", None)
    bw = 1.0 if until is None else (until - now) / cfg.wmax
    return observe(job, now, inv, running, cfg, ahead) + [min(HIGH, max(LOW, bw))]
