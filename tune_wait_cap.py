#!/usr/bin/env python3
"""Tune policy E's break-even multiplier k on CHECK seeds only (never the evaluation seeds 0-49).

  python3 tune_wait_cap.py                     # k in 0.25 0.5 1 2, seeds 500000-500099, both loads (E1 setting)

Selection rule, fixed BEFORE the run (2026-11-29):
  among the k whose mean JCT (averaged over both loads) is not worse than C's on the same seeds, take the one with the
  lowest p95 JCT (averaged over both loads); if no k qualifies, the cap is dropped and that is reported.
Output: a NEW results/waitcap-<stamp>.md/.json. Policy E's CAP_K is then set by hand to the selected value.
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

HERE = os.path.dirname(os.path.abspath(__file__))
SEED_MIN = 1000                                   # evaluation seeds 0-49 are never used for tuning
KS = (0.25, 0.5, 1.0, 2.0)


def one(spec):
    label, pol, k, load, s = spec
    assert s >= SEED_MIN
    with cost_overrides(PERF_MODEL_COST):
        inv0 = simulate._inv0()
        tasks = simulate.enrich(simulate.workload(60, simulate.LOADS[load], random.Random(s), inv0), s, inv0, True)
        r = simulate.run_policy(POLICIES[pol].decide, tasks, inv0, s, Cfg(cap_k=k))
    return spec, {m: r[m] for m in ("mean_jct", "p95_jct", "tier1_pct", "fallbacks", "util_pct", "stranded_gpus",
                                    "max_vol_wait", "required_fallbacks")}


def ci(d):
    return statistics.mean(d), 1.96 * statistics.stdev(d) / len(d) ** 0.5


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed-start", type=int, default=500000)
    ap.add_argument("--seeds", type=int, default=100)
    ap.add_argument("--procs", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--outdir", default=os.path.join(HERE, "results"))
    a = ap.parse_args(argv)
    if a.seed_start < SEED_MIN:
        raise SystemExit(f"--seed-start must be >= {SEED_MIN}: never tune on evaluation seeds")
    seeds = range(a.seed_start, a.seed_start + a.seeds)
    arms = [("A", "immediate", None), ("C", "completion_q", None)] + \
        [(f"E(k={k:g})", "completion_q_cap", k) for k in KS]
    specs = [(lbl, pol, k, ld, s) for lbl, pol, k in arms for ld in simulate.LOADS for s in seeds]
    t0 = time.time()
    with multiprocessing.get_context("fork").Pool(a.procs) as pool:
        res = pool.map(one, specs, chunksize=4)
    runs = {}
    for (lbl, _, _, ld, s), r in res:
        runs.setdefault((lbl, ld), []).append(r)
    md = [f"# Policy E wait cap: tuning k on check seeds\n\n{datetime.datetime.now():%Y-%m-%d %H:%M}. E1 setting (perf "
          f"model on, σ = 0, W_max = 120), seeds {seeds.start}-{seeds.stop - 1} (training range; evaluation seeds "
          f"0-49 untouched), 60 jobs, both loads. Paired Δ vs C, mean ± 95% CI, * = CI excludes 0.\n\n"
          "Selection rule (fixed before the run): among k with mean JCT (avg over loads) not worse than C, the lowest "
          "p95 JCT (avg over loads).\n"]
    js = {"args": vars(a), "ks": KS, "loads": {}}
    for ld in simulate.LOADS:
        md.append(f"\n## Load {ld}\n\n| arm | mean JCT | p95 JCT | tier-1 % | fallbacks | util % | stranded GPUs "
                  "| Δ mean JCT vs C | Δ p95 JCT vs C |\n|---|---|---|---|---|---|---|---|---|\n")
        js["loads"][ld] = {}
        base = runs[("C", ld)]
        for lbl, _, _ in arms:
            rs = runs[(lbl, ld)]
            agg = {m: statistics.mean(r[m] for r in rs) for m in rs[0]}
            row = [f"{agg['mean_jct']:.2f}", f"{agg['p95_jct']:.2f}", f"{agg['tier1_pct']:.1f}",
                   f"{agg['fallbacks']:.2f}", f"{agg['util_pct']:.1f}", f"{agg['stranded_gpus']:.2f}"]
            pv = {}
            for m in ("mean_jct", "p95_jct"):
                mu, h = ci([x[m] - y[m] for x, y in zip(rs, base)])
                pv[m] = (mu, h)
                row.append("—" if lbl == "C" else f"{mu:+.2f} ± {h:.2f}" + (" *" if abs(mu) > h else ""))
            md.append(f"| {lbl} | " + " | ".join(row) + " |\n")
            js["loads"][ld][lbl] = {"agg": agg, "paired_vs_C": pv}
    avg = lambda lbl, m: statistics.mean(js["loads"][ld][lbl]["agg"][m] for ld in simulate.LOADS)
    ok = [k for k in KS if avg(f"E(k={k:g})", "mean_jct") <= avg("C", "mean_jct") + 1e-9]
    chosen = min(ok, key=lambda k: avg(f"E(k={k:g})", "p95_jct")) if ok else None
    md.append("\n## Selection\n\n| k | mean JCT (avg loads) | p95 JCT (avg loads) | qualifies (mean ≤ C) |\n"
              "|---|---|---|---|\n" + f"| C | {avg('C', 'mean_jct'):.2f} | {avg('C', 'p95_jct'):.2f} | — |\n"
              + "".join(f"| {k:g} | {avg(f'E(k={k:g})', 'mean_jct'):.2f} | {avg(f'E(k={k:g})', 'p95_jct'):.2f} | "
                        f"{'yes' if k in ok else 'no'} |\n" for k in KS)
              + (f"\n**Selected k = {chosen:g}.**\n" if chosen is not None else
                 "\n**No k qualifies: mean JCT is worse than C for every k. The cap is dropped.**\n"))
    checks = [("W_max respected (max voluntary wait <= 120)",
               all(r["max_vol_wait"] <= 120 + 1e-6 for rs in runs.values() for r in rs)),
              ("no required job on a fallback tier", all(r["required_fallbacks"] == 0 for rs in runs.values() for r in rs))]
    md.append("\n## Checks\n\n| check | result |\n|---|---|\n" + "".join(f"| {c} | {'PASS' if v else 'FAIL'} |\n"
                                                                     for c, v in checks))
    md.append(f"\nCommand: `tune_wait_cap.py {' '.join(argv or [])}` ({time.time() - t0:.0f} s)\n")
    js.update({"qualifying": ok, "chosen": chosen, "checks": checks})
    os.makedirs(a.outdir, exist_ok=True)
    base = os.path.join(a.outdir, f"waitcap-{datetime.datetime.now():%Y%m%d-%H%M%S}")
    open(base + ".md", "w").write("".join(md))
    json.dump(js, open(base + ".json", "w"), indent=1, default=str)
    print("".join(md))
    print(f"saved {os.path.relpath(base, HERE)}.md and .json")


if __name__ == "__main__":
    import sys
    main(sys.argv[1:])
