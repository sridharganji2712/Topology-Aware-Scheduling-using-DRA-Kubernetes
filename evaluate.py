#!/usr/bin/env python3
"""Final evaluation (2026-11-29): ours (frag_aware + C) against four baselines, run ONCE on the evaluation seeds 0-49.

  python3 evaluate.py                    # simulation (3 loads x 5 arms x 50 seeds) + scheduling-latency benchmark
  python3 evaluate.py --skip-latency     # simulation only

Arms (strictness policy = wait or fall back; scorer = which devices inside the chosen tier):
  default DRA     A (immediate)     dra_default  stock kube-scheduler + DRA with the generator's claim: first fit
  always wait     F (always_wait)   frag_aware   strict: wait for the best tier until it frees or W_max
  greedy          A (immediate)     frag_aware   always fall back
  Sakkara-style   A (immediate)     best_fit     pack into the tightest root, never wait (Sakkara's rack packing,
                                                 adapted to PCIe-root level; not a reproduction of Sakkara)
  ours            C (completion_q)  frag_aware   queue-aware completion-time wait + fragmentation-aware placement
Setting: perf model on, sigma = 0, W_max = 120, 60 jobs, loads medium (mean gap 7), high (4), very high (3).
Metrics: mean / p95 JCT (wait + runtime), tier-1 % (jobs with a 2-tier ladder that got their best tier), stranded
GPUs (mean free GPUs no queued job can use), GPU utilisation %, throughput, makespan, co-location, mean wait.
Statistics: paired over seeds, mean ± 95% CI, * = CI excludes 0, † = Holm-Bonferroni significant within the table
(per metric, over the arms), for mean JCT, p95 JCT and tier-1 %.

Scheduling latency: the controller's decision step offline (policy decide -> frag_aware ranking -> enforce.scored_claim
-> controller tier trim -> JSON), on synthetic clusters made of 1, 4, 10 and 33 copies of the lab's plain nodes
(3 to 99 nodes, 16 to 528 GPUs), ~60% of GPUs busy, a FIFO queue; policy C against policy A. Kubernetes API calls
and the allocator are NOT included (the live end-to-end placement time is reported separately, results/controller-*).

Output: a NEW results/evaluation-<stamp>.md/.json; existing results are untouched.
"""
import argparse
import datetime
import json
import multiprocessing
import os
import random
import statistics
import time

import yaml

import simulate
from scoring.inventory import PERF_MODEL_COST, cost_overrides
from strictness import POLICIES, Cfg

HERE = os.path.dirname(os.path.abspath(__file__))
ARMS = [("default DRA", "immediate", "dra_default"), ("always wait", "always_wait", "frag_aware"),
        ("greedy", "immediate", "frag_aware"), ("Sakkara-style", "immediate", "best_fit"),
        ("ours", "completion_q", "frag_aware")]
LOADS = {"medium": 7.0, "high": 4.0, "very high": 3.0}
METRICS = [("mean_jct", "mean JCT", 1), ("p95_jct", "p95 JCT", 1), ("tier1_pct", "tier-1 %", 1),
           ("stranded_gpus", "stranded GPUs", 2), ("util_pct", "GPU util %", 1), ("throughput", "throughput", 4),
           ("makespan", "makespan", 0), ("colocated_pct", "multi-GPU on 1 root %", 1), ("mean_wait", "mean wait", 1),
           ("fallbacks", "fallbacks", 2)]
PAIRED = [("mean_jct", "Δ mean JCT"), ("p95_jct", "Δ p95 JCT"), ("tier1_pct", "Δ tier-1 %"),
          ("stranded_gpus", "Δ stranded GPUs"), ("util_pct", "Δ util %")]
HOLM = ("mean_jct", "p95_jct", "tier1_pct")
KEEP = [m for m, _, _ in METRICS] + ["placed_pct", "required_fallbacks", "strict_violated", "max_vol_wait", "fb_wait"]
WMAX = 120.0


# ================================================================================================ simulation
def run_full(spec, keep_jobs=False):
    """One (arm, load, seed) run of the final evaluation -> the full simulator result dict (keep_jobs adds "jobs").
    The one code path for the evaluation; two_config_report.py calls it too."""
    label, pol, scorer, load, seed, tasks_n = spec
    with cost_overrides(PERF_MODEL_COST):
        inv0 = simulate._inv0()
        tasks = simulate.enrich(simulate.workload(tasks_n, LOADS[load], random.Random(seed), inv0), seed, inv0, True)
        return simulate.run_policy(POLICIES[pol].decide, tasks, inv0, seed, Cfg(wmax=WMAX, scorer=scorer),
                                   keep_jobs=keep_jobs)


def run_one(spec):
    r = run_full(spec)
    return spec, {k: r[k] for k in KEEP}


def ci(d):
    return statistics.mean(d), (1.96 * statistics.stdev(d) / len(d) ** 0.5 if len(d) > 1 else 0.0)


def paired_block(runs, base, others):
    """-> markdown table + json for `others` vs `base` (same seeds)."""
    pv = {a: {m: simulate.p_value([x[m] - y[m] for x, y in zip(runs[a], runs[base])]) for m in HOLM} for a in others}
    hm = simulate.holm_family(pv, HOLM)
    md = (f"| arm (vs {base}) | " + " | ".join(lbl for _, lbl in PAIRED) + " |\n|---|" + "---|" * len(PAIRED) + "\n")
    js = {}
    for a in others:
        cells, js[a] = [], {}
        for m, _ in PAIRED:
            mu, h = ci([x[m] - y[m] for x, y in zip(runs[a], runs[base])])
            js[a][m] = {"mean": mu, "ci": h, "p": pv[a].get(m), "holm": hm[a].get(m)}
            cells.append(f"{mu:+.2f} ± {h:.2f}" + (" *" if abs(mu) > h else "") + (" †" if hm[a].get(m) else ""))
        md += f"| {a} | " + " | ".join(cells) + " |\n"
    return md, js


def simulation(a):
    specs = [(lbl, pol, sc, ld, s, a.tasks) for ld in LOADS for lbl, pol, sc in ARMS for s in range(a.seeds)]
    with multiprocessing.get_context("fork").Pool(a.procs) as pool:
        res = pool.map(run_one, specs, chunksize=4)
    runs = {}
    for (lbl, _, _, ld, s, _), r in res:
        runs.setdefault(ld, {}).setdefault(lbl, [None] * a.seeds)[s] = r
    md, js = [], {}
    for ld in LOADS:
        rr = runs[ld]
        md.append(f"\n## Load {ld} (mean inter-arrival {LOADS[ld]})\n\nMean ± std over {a.seeds} seeds.\n\n| arm | "
                  + " | ".join(lbl for _, lbl, _ in METRICS) + " |\n|---|" + "---|" * len(METRICS) + "\n")
        agg = {}
        for lbl, _, _ in ARMS:
            agg[lbl] = {m: (statistics.mean(r[m] for r in rr[lbl]), statistics.pstdev(r[m] for r in rr[lbl]))
                        for m, _, _ in METRICS}
            md.append(f"| {lbl} | " + " | ".join(f"{agg[lbl][m][0]:.{d}f} ± {agg[lbl][m][1]:.{d}f}"
                                                for m, _, d in METRICS) + " |\n")
        m1, j1 = paired_block(rr, "default DRA", [x for x, _, _ in ARMS if x != "default DRA"])
        m2, j2 = paired_block(rr, "ours", [x for x, _, _ in ARMS if x != "ours"])
        md.append("\nPaired vs default DRA (same seeds), mean ± 95% CI; * = CI excludes 0; † = Holm significant:\n\n"
                  + m1 + "\nPaired vs ours (negative = the baseline is better than ours):\n\n" + m2)
        js[ld] = {"agg": agg, "vs_default": j1, "vs_ours": j2, "runs": rr}
    return md, js


def claim_summary(js):
    """Ours vs every baseline, per load: Δ = baseline - ours (positive = ours is better for JCT)."""
    md = ["\n## Ours vs each baseline (Δ = baseline − ours; for JCT positive means ours is better)\n\n"
          "| load | baseline | Δ mean JCT | Δ p95 JCT | Δ tier-1 % (ours − baseline) |\n|---|---|---|---|---|\n"]
    for ld in LOADS:
        for b, _, _ in ARMS:
            if b == "ours":
                continue
            v = js[ld]["vs_ours"][b]
            cell = lambda m, s=1: (f"{s * v[m]['mean']:+.2f} ± {v[m]['ci']:.2f}"
                                   + (" *" if abs(v[m]["mean"]) > v[m]["ci"] else "") + (" †" if v[m]["holm"] else ""))
            md.append(f"| {ld} | {b} | {cell('mean_jct')} | {cell('p95_jct')} | {cell('tier1_pct', -1)} |\n")
    return "".join(md)


def checks(js, full=True):
    out = []
    every = [(ld, a, r) for ld in LOADS for a, rs in js[ld]["runs"].items() for r in rs]
    out.append(("every job placed (all arms, loads, seeds)", all(r["placed_pct"] == 100.0 for _, _, r in every), ""))
    out.append(("no required job on a fallback tier", all(r["required_fallbacks"] == 0 for _, _, r in every), ""))
    out.append(("no strict job without its one-root guarantee", all(r["strict_violated"] == 0 for _, _, r in every), ""))
    worst = max(r["max_vol_wait"] for _, _, r in every)
    out.append(("W_max respected (voluntary wait <= 120)", worst <= WMAX + 1e-6, f"max {worst:.2f}"))
    aw = [r for ld in LOADS for r in js[ld]["runs"]["always wait"] if r["fallbacks"]]
    out.append(("always wait falls back only after W_max (mean fallback wait >= 120 whenever it falls back)",
                all(r["fb_wait"] >= WMAX - 1e-6 for r in aw), f"{len(aw)} runs with fallbacks"))
    ref_path = os.path.join(HERE, "results", "strictness-20261122-144220.json")
    if not full:
        out.append(("ours / greedy reproduce the reference E1 C / A", True, "SKIPPED: only comparable at 50 seeds x 60 jobs"))
    elif os.path.exists(ref_path):
        ref = json.load(open(ref_path))["results"]["E1"]
        bad = []
        for ld in ("medium", "high"):
            for arm, old in (("ours", "D+"), ("greedy", "A")):
                for m in ("mean_jct", "p95_jct", "tier1_pct", "fallbacks"):
                    if abs(js[ld]["agg"][arm][m][0] - ref[ld]["agg"][old][m][0]) > 1e-9:
                        bad.append(f"{ld} {arm} {m}")
        out.append(("ours / greedy reproduce the reference E1 C / A exactly (medium, high; 4 metrics)", not bad,
                    ", ".join(bad[:4])))
    return out


# ================================================================================================ latency
def synthetic_cluster(copies):
    import claimgen
    import topo
    from scoring.inventory import Inventory
    raw = yaml.safe_load(open(os.path.join(HERE, "topology.yaml")))["nodes"]
    nodes = {}
    for k in range(copies):
        for nid, spec in raw.items():
            n = topo.Node(f"{nid}c{k}", spec)
            if n.mode == "plain":
                nodes[n.id] = n
    inv0 = Inventory.from_topology(nodes)
    for g in inv0.gpus:
        g.uuid = f"uuid-{g.node}-{g.name}"
    return inv0, claimgen.caps_offline(nodes)


def latency_state(inv0, rng, copies):
    """~60% of GPUs busy (placed with frag_aware), running jobs with estimated ends, a FIFO queue of 4 x copies jobs."""
    from strictness.common import best, feasible_tiers, job_class, make_tiers, ref_quality, C_BY_CLASS

    def job(i):
        r, g = rng.random(), 8
        for size, p in simulate.SIZES:
            if r < p:
                g = size
                break
            r -= p
        j = {"id": i, "gpus": g, "needs_nic": g <= 4 and rng.random() < 0.5,
             "locality": "required" if rng.random() < 0.3 else "preferred", "dur": rng.uniform(20, 60), "arrive": 0.0}
        j["cls"] = job_class(g, j["needs_nic"])
        j.update(base=j["dur"], est=j["dur"], c=C_BY_CLASS[j["cls"]], arrived=rng.uniform(0, 10),
                 tiers=make_tiers(g, j["needs_nic"], j["locality"], inv0))
        j["q_ref"] = ref_quality(j, inv0)
        return j
    inv, running, i = inv0.copy(), [], 0
    while len(inv.used) < 0.6 * len(inv.gpus) and i < 10000:
        j = job(i)
        i += 1
        ks = feasible_tiers(inv, j)
        if ks:
            p = best(inv, j, ks[-1])
            inv.take(p)
            running.append((10.0 + rng.uniform(1, 60), p))
    queue = [job(10000 + q) for q in range(4 * copies)]
    return inv, running, queue


def latency(a):
    import controller.run as crun
    from scoring import enforce, frag_aware
    from strictness.common import is_place, tier_task
    sizes, rows, js = (1, 4, 10, 33), [], {}
    with cost_overrides(PERF_MODEL_COST):
        for copies in sizes:
            inv0, caps = synthetic_cluster(copies)
            rng = random.Random(f"latency-{copies}")
            inv, running, queue = latency_state(inv0, rng, copies)
            for pid in ("immediate", "completion_q"):
                decide, times, places = POLICIES[pid].decide, [], 0
                t_cell = time.perf_counter()
                n = 0
                while n < a.latency_samples and time.perf_counter() - t_cell < a.latency_budget:
                    k = n % len(queue)
                    job, ahead = queue[k], queue[:k]
                    t0 = time.perf_counter()
                    d = decide(job, 10.0, inv, running, Cfg(wmax=WMAX), ahead)
                    if is_place(d):
                        ranked = frag_aware.rank(inv, tier_task(job, d.tier), None)
                        task = {"name": f"j{job['id']}", "class": job["cls"], "gpus": job["gpus"],
                                "needs_nic": job["needs_nic"], "locality": job["locality"]}
                        dev, rep = enforce.scored_claim(task, ranked, caps, 3)
                        dev = crun.Controller._from_tier(dev, job["tiers"][d.tier])
                        json.dumps(dev)
                        places += 1
                    times.append(1000 * (time.perf_counter() - t0))
                    n += 1
                times.sort()
                cell = {"nodes": len(inv0.nodes), "gpus": len(inv0.gpus), "queue": len(queue), "n": len(times),
                        "place_share": places / len(times), "median_ms": statistics.median(times),
                        "p95_ms": times[int(0.95 * (len(times) - 1))], "max_ms": times[-1]}
                js[f"{copies}:{pid}"] = cell
                rows.append((pid, cell))
                print(f"  latency {len(inv0.nodes):>3} nodes {pid:13s} median {cell['median_ms']:8.2f} ms  "
                      f"p95 {cell['p95_ms']:8.2f} ms  (n {cell['n']}, place {cell['place_share']:.0%})", flush=True)
    md = ("\n## Scheduling latency of the decision step (offline, ms)\n\nPolicy decide → frag_aware ranking → claim "
          "built (enforce.scored_claim + tier trim) → JSON. Synthetic clusters of copies of the lab's plain nodes, "
          "~60% GPUs busy, FIFO queue of 4 jobs per copy; one process, wall clock. Kubernetes API calls and the "
          "allocator are not included.\n\n| policy | nodes | GPUs | queue | samples | placed | median ms | p95 ms | "
          "max ms |\n|---|---|---|---|---|---|---|---|---|\n"
          + "".join(f"| {'A (immediate)' if p == 'immediate' else 'C (ours)'} | {c['nodes']} | {c['gpus']} | "
                    f"{c['queue']} | {c['n']} | {c['place_share']:.0%} | {c['median_ms']:.2f} | {c['p95_ms']:.2f} | "
                    f"{c['max_ms']:.2f} |\n" for p, c in rows))
    return md, js


# ================================================================================================ main
def strip_runs(d):
    return {k: strip_runs(v) for k, v in d.items() if k != "runs"} if isinstance(d, dict) else d


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seeds", type=int, default=50)
    ap.add_argument("--tasks", type=int, default=60)
    ap.add_argument("--procs", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--skip-latency", action="store_true")
    ap.add_argument("--latency-only", action="store_true", help="only the latency benchmark -> results/latency-*.md")
    ap.add_argument("--latency-samples", type=int, default=200)
    ap.add_argument("--latency-budget", type=float, default=60.0, help="max seconds per latency cell")
    ap.add_argument("--outdir", default=os.path.join(HERE, "results"))
    a = ap.parse_args(argv)
    t0 = time.time()
    if a.latency_only:
        lat_md, lat_js = latency(a)
        os.makedirs(a.outdir, exist_ok=True)
        base = os.path.join(a.outdir, f"latency-{datetime.datetime.now():%Y%m%d-%H%M%S}")
        when = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        cmd = " ".join(argv or [])
        open(base + ".md", "w").write(f"# Scheduling latency of the decision step\n\n{when}." + lat_md
                                      + f"\nCommand: `python3 evaluate.py {cmd}` ({time.time() - t0:.0f} s)\n")
        json.dump({"args": vars(a), "latency": lat_js}, open(base + ".json", "w"), indent=1)
        print(f"saved {os.path.relpath(base, HERE)}.md and .json")
        return
    md = [f"# Evaluation: ours (frag_aware + C) vs baselines\n\n{datetime.datetime.now():%Y-%m-%d %H:%M}. Evaluation "
          f"seeds 0-{a.seeds - 1}, {a.tasks} jobs per episode, perf model on, σ = 0, W_max = {WMAX:g}, plain nodes "
          f"n1-n3 (16 GPUs). Arms: " + "; ".join(f"**{l}** = policy {POLICIES[p].ID} + {s}" for l, p, s in ARMS)
          + ".\n"]
    print("== simulation", flush=True)
    sim_md, sim_js = simulation(a)
    md += sim_md
    md.append(claim_summary(sim_js))
    lat_js = {}
    if not a.skip_latency:
        print("== latency", flush=True)
        lat_md, lat_js = latency(a)
        md.append(lat_md)
    ch = checks(sim_js, full=(a.seeds == 50 and a.tasks == 60))
    md.append("\n## Checks\n\n| check | result | detail |\n|---|---|---|\n"
              + "".join(f"| {c} | {'PASS' if ok else 'FAIL'} | {d} |\n" for c, ok, d in ch))
    md.append(f"\nCommand: `python3 evaluate.py {' '.join(argv or [])}` ({time.time() - t0:.0f} s)\n")
    os.makedirs(a.outdir, exist_ok=True)
    base = os.path.join(a.outdir, f"evaluation-{datetime.datetime.now():%Y%m%d-%H%M%S}")
    open(base + ".md", "w").write("".join(md))
    json.dump({"args": vars(a), "arms": ARMS, "loads": LOADS, "simulation": strip_runs(sim_js), "latency": lat_js,
               "checks": ch}, open(base + ".json", "w"), indent=1, default=str)
    print("".join(md[-2:]))
    print(f"saved {os.path.relpath(base, HERE)}.md and .json")


if __name__ == "__main__":
    import sys
    main(sys.argv[1:])
