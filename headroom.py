#!/usr/bin/env python3
"""Plan 11, P0.5: is there anything for a learned strictness policy to win? (clairvoyant rollout oracle)

  .venv/bin/python headroom.py                 # 50 seeds x 60 jobs, medium + high load (the E1 setting)
  .venv/bin/python headroom.py --seeds 3       # quick look

The only question a strictness policy answers is the DILEMMA: a preferred job whose best tier (root) is busy while the
worse tier (node) is free, and it has waited less than W_max. Every other state has a fixed answer that every policy
gives (tier 0 free -> Place(0); nothing free -> Wait; required job -> tier 0 only; W_max reached -> place).

The oracle walks through an episode's dilemmas in order. At each one it tries three actions:
  FALL_BACK  Place(1) now
  WAIT       re-decide in DELTA time units (or at the next event, whichever comes first)
  BASE       whatever the base policy (C, completion_q) does
plays the REST of the episode with the base policy, using the real future (arrivals, runtimes), and keeps the action
with the lowest objective. Because BASE is always a candidate, the oracle is never worse than C (rollout policy
improvement, Bertsekas). It knows the future, so it is NOT an online policy: its gain over C is the room a policy that
only sees the present (RL included) has to work with, under this one-step-lookahead search. A full clairvoyant
optimum could be better still, so this is a lower estimate of the true ceiling, but a cheap and honest one.

Objectives: "mean" = mean JCT (the RL reward of plan 11 D4), "p95" = p95 JCT, ties broken by mean JCT.
Nothing in simulate.py, strictness/ or scoring/ is changed; results go to a NEW results/headroom-<stamp>.md/.json.
"""
import argparse
import datetime
import json
import multiprocessing
import os
import random
import statistics
import time

import simulate
from scoring.inventory import PERF_MODEL_COST, cost_overrides
from strictness import POLICIES, Cfg
from strictness.common import EPS, Place, Wait, feasible_tiers

HERE = os.path.dirname(os.path.abspath(__file__))
FALL_BACK, WAIT, BASE = "F", "W", "B"
DELTA = 5.0                                       # plan 11 D3: WAIT = re-decide after 5 time units at the latest
BASE_POLICY = "completion_q"                      # C


def is_dilemma(job, now, inv, cfg):
    """The only state where strictness policies differ (see module docstring)."""
    return len(job["tiers"]) == 2 and feasible_tiers(inv, job) == [1] and now - job["arrived"] < cfg.wmax - EPS


class Scripted:
    """A decide() that plays a fixed action prefix at the first len(actions) dilemmas, then the base policy."""

    def __init__(self, base, actions, delta=DELTA):
        self.base, self.actions, self.delta, self.n = base, actions, delta, 0

    def __call__(self, job, now, inv, running, cfg, ahead=()):
        if is_dilemma(job, now, inv, cfg):
            i, self.n = self.n, self.n + 1
            a = self.actions[i] if i < len(self.actions) else BASE
            if a == FALL_BACK:
                return Place(1)
            if a == WAIT:
                return Wait(min(now + self.delta, job["arrived"] + cfg.wmax))
        return self.base(job, now, inv, running, cfg, ahead)


def episode(seed, inter, tasks_n):
    inv0 = simulate._inv0()
    tasks = simulate.enrich(simulate.workload(tasks_n, inter, random.Random(seed), inv0), seed, inv0, True)
    return tasks, inv0


def rollout(tasks, inv0, seed, cfg, actions, base):
    dec = Scripted(base, actions)
    r = simulate.run_policy(dec, tasks, inv0, seed, cfg)
    return r, dec.n


def key(r, objective):
    return (r["p95_jct"], r["mean_jct"]) if objective == "p95" else (r["mean_jct"],)


def oracle(tasks, inv0, seed, cfg, objective, base):
    """Greedy one-step lookahead over the dilemmas, base policy afterwards. -> (result, stats)."""
    prefix, (cur, n) = [], rollout(tasks, inv0, seed, cfg, [], base)
    first_n, rollouts, changed = n, 1, 0
    while n > len(prefix):                        # there is a dilemma at position len(prefix)
        best = (key(cur, objective), BASE, cur, n)
        for a in (FALL_BACK, WAIT):
            r, m = rollout(tasks, inv0, seed, cfg, prefix + [a], base)
            rollouts += 1
            if key(r, objective) < tuple(v - 1e-9 for v in best[0]):
                best = (key(r, objective), a, r, m)
        _, a, cur, n = best
        prefix.append(a)
        changed += a != BASE
    return cur, {"dilemmas_base": first_n, "dilemmas_oracle": len(prefix), "changed": changed,
                 "fall_backs": prefix.count(FALL_BACK), "waits": prefix.count(WAIT), "rollouts": rollouts}


def one(spec):
    seed, load, objective, tasks_n, wmax = spec
    t0 = time.perf_counter()
    with cost_overrides(PERF_MODEL_COST):
        tasks, inv0 = episode(seed, simulate.LOADS[load], tasks_n)
        cfg = Cfg(wmax=wmax)
        out = {"seed": seed, "load": load, "objective": objective}
        if objective == "mean":                   # the reference arms, once per (seed, load)
            for arm, pol in (("A", "immediate"), ("B", "completion"), ("C", "completion_q")):
                out[arm] = simulate.run_policy(POLICIES[pol].decide, tasks, inv0, seed, cfg)
        r, st = oracle(tasks, inv0, seed, cfg, objective, POLICIES[BASE_POLICY].decide)
    out["oracle"], out["stats"], out["secs"] = r, st, time.perf_counter() - t0
    return out


def ci(d):
    m = statistics.mean(d)
    return m, (1.96 * statistics.stdev(d) / len(d) ** 0.5 if len(d) > 1 else 0.0)


def strip(r):
    return {k: v for k, v in r.items() if k != "sub"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seeds", type=int, default=50)
    ap.add_argument("--tasks", type=int, default=60)
    ap.add_argument("--wmax", type=float, default=120.0)
    ap.add_argument("--procs", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--outdir", default=os.path.join(HERE, "results"))
    a = ap.parse_args(argv)
    t0 = time.time()
    specs = [(s, ld, obj, a.tasks, a.wmax) for ld in simulate.LOADS for obj in ("mean", "p95") for s in range(a.seeds)]
    with multiprocessing.get_context("fork").Pool(a.procs) as pool:
        res = pool.map(one, specs, chunksize=1)
    by = {(r["load"], r["objective"], r["seed"]): r for r in res}

    md = [f"# Headroom check: clairvoyant rollout oracle vs the strictness policies (plan 11 P0.5)\n\n"
          f"{datetime.datetime.now():%Y-%m-%d %H:%M}. E1 setting: perf model on, σ = 0, W_max = {a.wmax:g}, "
          f"{a.tasks} jobs × {a.seeds} seeds per load. The oracle tries FALL_BACK / WAIT {DELTA:g} / C at every "
          f"dilemma, continues with C (policy {BASE_POLICY}) using the real future, and keeps the best; it can never "
          f"be worse than C. Paired Δ over seeds, mean ± 95% CI.\n"]
    js = {"args": vars(a), "delta": DELTA, "base": BASE_POLICY, "loads": {}}
    for ld in simulate.LOADS:
        refs = [by[(ld, "mean", s)] for s in range(a.seeds)]
        om = [by[(ld, "mean", s)]["oracle"] for s in range(a.seeds)]
        op = [by[(ld, "p95", s)]["oracle"] for s in range(a.seeds)]
        arms = {"A": [r["A"] for r in refs], "B": [r["B"] for r in refs], "C": [r["C"] for r in refs],
                "oracle(mean)": om, "oracle(p95)": op}
        md.append(f"\n## Load {ld} (mean inter-arrival {simulate.LOADS[ld]})\n\n"
                  "| arm | mean JCT | p95 JCT | tier-1 % | fallbacks |\n|---|---|---|---|---|\n")
        for n, rs in arms.items():
            md.append(f"| {n} | {statistics.mean(r['mean_jct'] for r in rs):.2f} | "
                      f"{statistics.mean(r['p95_jct'] for r in rs):.2f} | "
                      f"{statistics.mean(r['tier1_pct'] for r in rs):.1f} | "
                      f"{statistics.mean(r['fallbacks'] for r in rs):.2f} |\n")
        md.append("\n| comparison | Δ mean JCT | Δ mean JCT % | Δ p95 JCT | Δ p95 JCT % |\n|---|---|---|---|---|\n")
        jl = {"agg": {n: {m: statistics.mean(r[m] for r in rs) for m in ("mean_jct", "p95_jct", "tier1_pct",
                                                                          "fallbacks")} for n, rs in arms.items()},
              "paired": {}}
        for n, base in (("oracle(mean)", "C"), ("oracle(p95)", "C"), ("C", "A"), ("oracle(mean)", "A")):
            row = []
            for m in ("mean_jct", "p95_jct"):
                d = [x[m] - y[m] for x, y in zip(arms[n], arms[base])]
                mu, h = ci(d)
                pct = 100 * mu / statistics.mean(y[m] for y in arms[base])
                row += [f"{mu:+.2f} ± {h:.2f}" + (" *" if abs(mu) > h else ""), f"{pct:+.1f}%"]
                jl["paired"][f"{n} vs {base} {m}"] = {"mean": mu, "ci": h, "pct": pct}
            md.append(f"| {n} vs {base} | " + " | ".join(row) + " |\n")
        st = [by[(ld, "mean", s)]["stats"] for s in range(a.seeds)]
        tot = lambda k: sum(x[k] for x in st)
        md.append(f"\nOracle(mean) decisions: {tot('dilemmas_oracle')} dilemmas over {a.seeds} episodes "
                  f"({tot('dilemmas_oracle') / a.seeds:.1f} per episode; C alone meets {tot('dilemmas_base') / a.seeds:.1f}); "
                  f"the oracle overrode C at {tot('changed')} of them ({100 * tot('changed') / max(1, tot('dilemmas_oracle')):.1f}%: "
                  f"{tot('fall_backs')} fall back, {tot('waits')} wait). Episodes where the oracle beats C on mean JCT: "
                  f"{sum(o['mean_jct'] < c['mean_jct'] - 1e-9 for o, c in zip(om, arms['C']))}/{a.seeds}.\n")
        jl["oracle_stats"] = st
        jl["runs"] = {n: [strip(r) for r in rs] for n, rs in arms.items()}
        js["loads"][ld] = jl
    never_worse = all(by[(ld, "mean", s)]["oracle"]["mean_jct"] <= by[(ld, "mean", s)]["C"]["mean_jct"] + 1e-9
                      for ld in simulate.LOADS for s in range(a.seeds))
    md.append(f"\n## Checks\n\n| check | result |\n|---|---|\n"
              f"| oracle(mean) never worse than C on mean JCT, every seed and load | {'PASS' if never_worse else 'FAIL'} |\n")
    secs = time.time() - t0
    md.append(f"\nCommand: `headroom.py {' '.join(argv or [])}` ({secs:.0f} s, {a.procs} processes)\n")
    os.makedirs(a.outdir, exist_ok=True)
    base = os.path.join(a.outdir, f"headroom-{datetime.datetime.now():%Y%m%d-%H%M%S}")
    open(base + ".md", "w").write("".join(md))
    json.dump(js, open(base + ".json", "w"), indent=1, default=str)
    print("".join(md))
    print(f"saved {os.path.relpath(base, HERE)}.md and .json")


if __name__ == "__main__":
    import sys
    main(sys.argv[1:])
