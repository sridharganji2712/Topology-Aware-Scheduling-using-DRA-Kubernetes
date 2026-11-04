#!/usr/bin/env python3
"""Offline comparison of the placement scorers on the lab topology (discrete-event simulation).

  python3 simulate.py                      # all scorers, 2 load levels, 50 seeds, lambda sweep -> results/scoring-*.md
  python3 simulate.py --seeds 3 --tasks 40 # quicker

Every arm sees the SAME task stream per seed (same arrivals, sizes, durations). Tasks that cannot be placed wait in a
FIFO queue with backfill and are retried whenever GPUs are released. Device behaviour follows verified lab facts
(first-fit in device order, priority-based node preference, NICs shareable). This measures placement quality and
waiting, NOT speedups: the mock GPUs do no work, so there is no runtime model here (see docs/02-scoring-comparison.md).
"""
import argparse
import datetime
import heapq
import json
import os
import random
import statistics

import topo
from scoring import SCORERS, frag_aware
from scoring.inventory import Inventory, candidates, capacity, quality

HERE = os.path.dirname(os.path.abspath(__file__))
LOADS = {"medium": 7.0, "high": 4.0}         # mean inter-arrival time (time units); job duration is 20..60
SIZES = [(1, 0.35), (2, 0.35), (4, 0.20), (8, 0.10)]


def workload(n, inter, rng, inv0):
    tasks, t = [], 0.0
    for i in range(n):
        t += rng.expovariate(1 / inter)
        r, g = rng.random(), SIZES[-1][0]
        for size, p in SIZES:
            if r < p:
                g = size
                break
            r -= p
        task = {"id": i, "gpus": g, "needs_nic": g <= 4 and rng.random() < 0.5,
                "locality": "required" if rng.random() < 0.3 else "preferred",
                "arrive": t, "dur": rng.uniform(20, 60)}
        if not candidates(inv0, task):          # never generate a strict job the empty cluster cannot hold
            task["locality"] = "preferred"
        tasks.append(task)
    return tasks


def run(scorer, tasks, inv0, seed):
    inv, rng = inv0.copy(), random.Random(seed)
    queue, deps, recs, caps = [], [], {}, []
    i, now, end = 0, 0.0, 0.0

    def schedule(now):
        for t in list(queue):
            ranked = scorer(inv, t, rng)
            if ranked:
                p = ranked[0]
                inv.take(p)
                queue.remove(t)
                heapq.heappush(deps, (now + t["dur"], t["id"], p))
                recs[t["id"]] = {"wait": now - t["arrive"], "p": p, "t": t}

    while i < len(tasks) or deps:
        na = tasks[i]["arrive"] if i < len(tasks) else float("inf")
        nd = deps[0][0] if deps else float("inf")
        if na <= nd:
            now = na
            caps.append(capacity(inv))
            queue.append(tasks[i])
            i += 1
        else:
            now, _, p = heapq.heappop(deps)
            end = now
            inv.release(p)
        schedule(now)
    placed = list(recs.values())
    multi = [r for r in placed if r["t"]["gpus"] > 1]
    nic = [r for r in placed if r["t"]["needs_nic"]]
    strict = [r for r in placed if r["t"]["locality"] == "required"]
    waits = sorted(r["wait"] for r in placed)
    return {
        "placed_pct": 100 * len(placed) / len(tasks),
        "mean_wait": statistics.mean(waits) if waits else 0,
        "p95_wait": waits[int(0.95 * (len(waits) - 1))] if waits else 0,
        "strict_mean_wait": statistics.mean(r["wait"] for r in strict) if strict else 0,
        "colocated_pct": 100 * sum(r["p"].roots_spanned == 1 for r in multi) / len(multi) if multi else 100,
        "nic_aligned_pct": 100 * sum(r["p"].nic_aligned for r in nic) / len(nic) if nic else 100,
        "mean_quality": statistics.mean(quality(r["p"]) for r in placed) if placed else 0,
        "mean_capacity": statistics.mean(caps) if caps else 0,
        "strict_violated": sum(1 for r in strict if r["p"].roots_spanned != 1
                               or (r["t"]["needs_nic"] and not r["p"].nic_aligned)),
        "makespan": end,
    }


METRICS = [("placed_pct", "placed %", 1), ("mean_wait", "mean wait", 1), ("p95_wait", "p95 wait", 1),
           ("strict_mean_wait", "strict-job wait", 1), ("colocated_pct", "multi-GPU on 1 root %", 1),
           ("nic_aligned_pct", "GPU+NIC same root %", 1), ("mean_quality", "mean quality", 3),
           ("mean_capacity", "free capacity (frag)", 2), ("strict_violated", "strict violated", 2),
           ("makespan", "makespan", 0)]


def aggregate(runs):
    return {k: (statistics.mean(r[k] for r in runs), statistics.pstdev(r[k] for r in runs)) for k, _, _ in METRICS}


def table(rows):
    head = "| arm | " + " | ".join(lbl for _, lbl, _ in METRICS) + " |\n|---|" + "---|" * len(METRICS) + "\n"
    return head + "".join("| " + arm + " | " + " | ".join(f"{agg[k][0]:.{d}f} ± {agg[k][1]:.{d}f}" for k, _, d in METRICS)
                          + " |\n" for arm, agg in rows)


PAIRED = [("mean_wait", "Δ mean wait"), ("p95_wait", "Δ p95 wait"), ("strict_mean_wait", "Δ strict-job wait"),
          ("colocated_pct", "Δ on 1 root %"), ("mean_capacity", "Δ free capacity")]


def paired(arm_runs, base_runs):
    """Per-seed difference vs the baseline (same task stream): mean and 95% CI half-width."""
    out = {}
    for k, _ in PAIRED:
        d = [a[k] - b[k] for a, b in zip(arm_runs, base_runs)]
        half = 1.96 * statistics.stdev(d) / len(d) ** 0.5 if len(d) > 1 else 0
        out[k] = (statistics.mean(d), half)
    return out


def paired_table(rows, base):
    head = f"| arm (vs {base}) | " + " | ".join(lbl for _, lbl in PAIRED) + " |\n|---|" + "---|" * len(PAIRED) + "\n"
    return head + "".join("| " + arm + " | " + " | ".join(
        f"{p[k][0]:+.2f} ± {p[k][1]:.2f}" + (" *" if abs(p[k][0]) > p[k][1] else "") for k, _ in PAIRED) + " |\n"
        for arm, p in rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seeds", type=int, default=50)
    ap.add_argument("--tasks", type=int, default=60)
    a = ap.parse_args()
    inv0 = Inventory.from_topology(topo.load_topology())
    out, md = {}, []
    md.append(f"# Scorer comparison (simulation)\n\n{datetime.datetime.now():%Y-%m-%d %H:%M}, topology.yaml plain nodes "
              f"{inv0.nodes}, {len(inv0.gpus)} GPUs, {a.tasks} tasks x {a.seeds} seeds per load. Mean ± std over seeds.\n")
    for load, inter in LOADS.items():
        rows, out[load] = [], {}
        for name, mod in SCORERS.items():
            runs = [run(mod.rank, workload(a.tasks, inter, random.Random(s), inv0), inv0, s) for s in range(a.seeds)]
            out[load][name] = {"agg": aggregate(runs), "runs": runs}
            rows.append((name, out[load][name]["agg"]))
        md.append(f"\n## Load: {load} (mean inter-arrival {inter})\n\n" + table(rows))
        print(f"\n== load {load}\n" + table(rows))
        base = out[load]["dra_default"]["runs"]
        prow = [(n, paired(out[load][n]["runs"], base)) for n in SCORERS if n != "dra_default"]
        for n, p in prow:
            out[load][n]["paired_vs_dra_default"] = p
        md.append(f"\nPaired difference vs dra_default (same seeds), mean ± 95% CI; * = CI excludes 0:\n\n"
                  + paired_table(prow, "dra_default"))
        print(paired_table(prow, "dra_default"))
    # lambda sweep for frag_aware at high load
    rows, out["lambda_sweep"] = [], {}
    for lam in (0.0, 0.25, 0.5, 1.0, 2.0):
        f = lambda inv, t, rng, lam=lam: frag_aware.rank(inv, t, rng, lam)
        runs = [run(f, workload(a.tasks, LOADS["high"], random.Random(s), inv0), inv0, s) for s in range(a.seeds)]
        out["lambda_sweep"][str(lam)] = {"agg": aggregate(runs)}
        rows.append((f"frag_aware λ={lam}", aggregate(runs)))
    md.append("\n## frag_aware λ sweep (high load)\n\n" + table(rows))
    print("\n== lambda sweep (high)\n" + table(rows))
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    base = os.path.join(HERE, "results", f"scoring-{stamp}")
    open(base + ".md", "w").write("".join(md))
    json.dump({"args": vars(a), "results": {ld: {arm: {k: v[k] for k in ("agg", "paired_vs_dra_default") if k in v}
                                                   for arm, v in d.items()} for ld, d in out.items()}},
              open(base + ".json", "w"), indent=1)
    print(f"\nsaved results/scoring-{stamp}.md and .json")


if __name__ == "__main__":
    main()
