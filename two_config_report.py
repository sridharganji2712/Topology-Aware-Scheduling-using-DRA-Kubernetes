#!/usr/bin/env python3
"""Two-configuration report (2026-11-30): stock-dra vs ours, for the thesis report and slides.

  .venv/bin/python two_config_report.py                       # full run -> results/two-config-<stamp>/
  .venv/bin/python two_config_report.py --skip-latency        # no offline latency benchmark

  label      wait-or-fall-back policy        GPU scorer    evaluate.py arm
  stock-dra  A  fallback-immediately         dra_default   "default DRA"
  ours       C  queue-aware-completion       frag_aware    "ours"

A REPRODUCTION and extraction of the final evaluation (results/evaluation-20261129-060003.json), restricted to these two
configurations: same code path (evaluate.run_full -> simulate.run_policy), same setting (perf model on, W_max 120,
60 jobs, σ = 0, bias 1, c-scale 1, loads medium/high/very-high = mean gap 7/4/3), same evaluation seeds 0-49. Nothing
is tuned. Steps (the run STOPS after step 1 if any shared number differs from the reference):

  1 reproduce    simulate, write raw/per_seed.csv, compare every shared aggregate / paired number EXACTLY with the
                 reference -> reproduction_check.md; repeat the simulation twice and require byte-identical raw CSVs
  2 extract      raw/per_seed.csv (config x load x seed) and raw/per_job.csv (one row per job)
  3 analyse      tables/absolute.csv, paired.csv, subgroups.csv, latency.csv, computed from the raw CSVs only
  4 figures      figures/f1..f9 (PNG 300 dpi + SVG + the plotted data as CSV)
  5 summaries    summary.md, key_numbers.json, README.md

Statistics: paired over seeds; Δ = ours − stock-dra; 95% CI = 1.96·sd/√n; p = simulate.p_value (paired z test, the
one used everywhere in the lab); Holm (a) ORIGINAL family = the marks of the final evaluation (5 configurations,
pre-registered, primary), read from the reference file; (b) TWO-CONFIGURATION family = Holm across the three loads per
metric (post hoc). Subgroups (simulate.SUBGROUPS) are post hoc.
"""
import argparse
import csv
import datetime
import glob
import hashlib
import io
import json
import multiprocessing
import os
import statistics
import subprocess
import sys
import time
from types import SimpleNamespace

import yaml

import evaluate
import simulate

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIGS = {"stock-dra": "default DRA", "ours": "ours"}          # report label -> evaluate.ARMS label
CONFIG_OF_ARM = {v: k for k, v in CONFIGS.items()}
ARMS = {lbl: (pol, sc) for lbl, pol, sc in evaluate.ARMS}
LOADS = {"medium": "medium", "high": "high", "very-high": "very high"}   # report label -> evaluate.LOADS key
LOAD_OF_KEY = {v: k for k, v in LOADS.items()}
POLICY_OF = {"stock-dra": "A (fallback-immediately)", "ours": "C (queue-aware-completion)"}
LAT_CONFIG = {"immediate": "stock-dra", "completion_q": "ours"}
COLORS = {"stock-dra": "#8C8C8C", "ours": "#1F77B4"}
FULL = {"seeds": 50, "tasks": 60}
REF_EVAL = "evaluation-20261129-060003.json"
REF_LIVE = "latency-live-20261129-063312.json"
REF_CONTROLLER = "controller-20261128-140101.json"
REF_OFFLINE_LAT = "latency-20261129-061722.json"

# (CSV column, simulator result key or None = computed from the per-job records, better direction, decimals, label)
METRICS = [
    ("mean_jct", "mean_jct", "lower", 1, "mean JCT"),
    ("p95_jct", "p95_jct", "lower", 1, "p95 JCT"),
    ("mean_wait", "mean_wait", "lower", 1, "mean wait"),
    ("mean_runtime", None, "lower", 1, "mean runtime"),
    ("mean_slowdown", "mean_slowdown", "lower", 3, "slowdown (JCT / base runtime)"),
    ("mean_runtime_stretch", None, "lower", 3, "runtime stretch (runtime / base runtime)"),
    ("best_tier_pct", "tier1_pct", "higher", 1, "best tier %"),
    ("fallbacks", "fallbacks", "lower", 2, "fallbacks per run"),
    ("multi_gpu_one_root_pct", "colocated_pct", "higher", 1, "multi-GPU jobs on one root %"),
    ("gpu_nic_same_root_pct", "nic_aligned_pct", "higher", 1, "GPU+NIC on one root %"),
    ("stranded_gpus", "stranded_gpus", "lower", 2, "stranded GPUs"),
    ("util_pct", "util_pct", "higher", 1, "GPU utilisation %"),
    ("makespan", "makespan", "lower", 0, "makespan"),
    ("throughput", "throughput", "higher", 4, "throughput (jobs / time unit)"),
]
MCOLS = [m[0] for m in METRICS]
META = {m[0]: m for m in METRICS}
COL_OF_KEY = {m[1]: m[0] for m in METRICS if m[1]}
CHECK_COLS = ["placed_pct", "required_fallbacks", "strict_violated", "max_vol_wait"]
SEED_COLS = ["config", "load", "seed"] + MCOLS + CHECK_COLS
JOB_COLS = ["config", "load", "seed", "job_id", "cls", "gpus", "needs_nic", "locality", "n_tiers", "tiers",
            "tier_placed", "tier_name", "arrive", "base_runtime", "wait", "runtime", "jct", "quality", "node",
            "roots_spanned", "nic_aligned"]
INT_COLS = {"seed", "fallbacks", "required_fallbacks", "strict_violated", "job_id", "gpus", "needs_nic", "n_tiers",
            "tier_placed", "roots_spanned", "nic_aligned"}
STR_COLS = {"config", "load", "cls", "locality", "tiers", "tier_name", "node"}
SUBGROUP_LABEL = {"two_tier": "two-tier jobs", "two_tier.training": "two-tier, training",
                  "two_tier.io_heavy": "two-tier, io_heavy", "one_tier": "one-tier jobs"}


def ref_file(name):
    """A reference result: results/reference/<name> (after the cleanup) or results/<name> (before it)."""
    for d in ("results/reference", "results"):
        p = os.path.join(HERE, d, name)
        if os.path.exists(p):
            return p
    raise FileNotFoundError(name)


def rel(p):
    return os.path.relpath(p, HERE)


# ================================================================================================ 1-2 simulate, extract
def _work(spec):
    return spec, evaluate.run_full(spec, keep_jobs=True)


def simulate_all(configs, seeds, tasks, procs):
    """-> {(config, load, seed): simulator result dict with "jobs"}; the evaluation's own run path."""
    specs = [(CONFIGS[c], *ARMS[CONFIGS[c]], LOADS[ld], s, tasks) for ld in LOADS for c in configs
             for s in range(seeds)]
    if procs <= 1:
        res = [_work(s) for s in specs]
    else:
        with multiprocessing.get_context("fork").Pool(procs) as pool:
            res = pool.map(_work, specs, chunksize=4)
    return {(CONFIG_OF_ARM[sp[0]], LOAD_OF_KEY[sp[3]], sp[4]): r for sp, r in res}


def seed_row(c, ld, s, r):
    row = {"config": c, "load": ld, "seed": s}
    for col, key, *_ in METRICS:
        if key:
            row[col] = r[key]
    jobs = r["jobs"]
    row["mean_runtime"] = statistics.mean(j["runtime"] for j in jobs)
    row["mean_runtime_stretch"] = statistics.mean(j["runtime"] / j["base"] for j in jobs)
    for k in CHECK_COLS:
        row[k] = r[k]
    return row


def job_rows(c, ld, s, r):
    return [{"config": c, "load": ld, "seed": s, "job_id": j["id"], "cls": j["cls"], "gpus": j["gpus"],
             "needs_nic": j["needs_nic"], "locality": j["locality"], "n_tiers": len(j["tiers"]),
             "tiers": "|".join(j["tiers"]), "tier_placed": j["tier"], "tier_name": j["tier_name"],
             "arrive": j["arrive"], "base_runtime": j["base"], "wait": j["wait"], "runtime": j["runtime"],
             "jct": j["jct"], "quality": j["quality"], "node": j["node"], "roots_spanned": j["roots_spanned"],
             "nic_aligned": j["nic_aligned"]} for j in r["jobs"]]


def raw_rows(results, configs, seeds):
    order = [(c, ld, s) for c in configs for ld in LOADS for s in range(seeds)]
    seeds_rows = [seed_row(c, ld, s, results[(c, ld, s)]) for c, ld, s in order]
    jobs = [j for c, ld, s in order for j in job_rows(c, ld, s, results[(c, ld, s)])]
    return seeds_rows, jobs


def _cell(v):
    return int(v) if isinstance(v, bool) else v       # str(float) is repr: floats round-trip exactly


def csv_text(cols, rows):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(cols)
    for r in rows:
        w.writerow([_cell(r[c]) for c in cols])
    return buf.getvalue()


def read_csv(path):
    """Typed rows of a raw CSV (ints, floats, strings by column; exact float round trip)."""
    out = []
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            out.append({k: (v if k in STR_COLS else int(v) if k in INT_COLS else float(v)) for k, v in r.items()})
    return out


def by_cell(seed_rows):
    """{(config, load): [rows in seed order]}."""
    out = {}
    for r in sorted(seed_rows, key=lambda r: r["seed"]):
        out.setdefault((r["config"], r["load"]), []).append(r)
    return out


# ================================================================================================ reproduction check
def compare_to_reference(ref_sim, seed_rows):
    """Every number the reference stores for these two configurations, recomputed from the per-seed rows exactly as
    evaluate.simulation() computes it. -> [dict(load, scope, metric, stat, ref, got, equal)]; equal means ==."""
    cell = by_cell(seed_rows)
    out = []

    def add(ld, scope, metric, stat, ref, got):
        out.append({"load": ld, "scope": scope, "metric": metric, "stat": stat, "ref": ref, "got": got,
                    "equal": ref == got})
    for ld, eld in LOADS.items():
        sim = ref_sim[eld]
        for c, arm in CONFIGS.items():
            for key, _, _ in evaluate.METRICS:
                xs = [r[COL_OF_KEY[key]] for r in cell[(c, ld)]]
                ref = sim["agg"][arm][key]
                add(ld, c, COL_OF_KEY[key], "mean over seeds", ref[0], statistics.mean(xs))
                add(ld, c, COL_OF_KEY[key], "std over seeds (population)", ref[1], statistics.pstdev(xs))
        for scope, a, b, block in (("ours − stock-dra", "ours", "stock-dra", sim["vs_default"]["ours"]),
                                   ("stock-dra − ours", "stock-dra", "ours", sim["vs_ours"]["default DRA"])):
            for key, _ in evaluate.PAIRED:
                col = COL_OF_KEY[key]
                d = [x[col] - y[col] for x, y in zip(cell[(a, ld)], cell[(b, ld)])]
                mu, h = evaluate.ci(d)
                add(ld, scope, col, "paired mean Δ", block[key]["mean"], mu)
                add(ld, scope, col, "paired 95% CI half-width", block[key]["ci"], h)
                if block[key]["p"] is not None:
                    add(ld, scope, col, "paired p", block[key]["p"], simulate.p_value(d))
    return out


def original_holm(ref_sim):
    """Holm marks of ours vs stock-dra from the final evaluation (5 configurations; pre-registered, primary).
    -> ({column: {load: bool}}, the two reference tables agree?). Only mean JCT, p95 JCT and tier-1 % were tested."""
    marks, agree = {}, True
    for ld, eld in LOADS.items():
        for key in evaluate.HOLM:
            a = ref_sim[eld]["vs_default"]["ours"][key]["holm"]
            b = ref_sim[eld]["vs_ours"]["default DRA"][key]["holm"]
            agree &= (a == b)
            marks.setdefault(COL_OF_KEY[key], {})[ld] = bool(a)
    return marks, agree


def internal_checks(results, seed_rows, job_rows_, tasks):
    """Raw-data sanity: the evaluation's own checks plus per-job / per-seed agreement."""
    out = []
    out.append(("every job placed", all(r["placed_pct"] == 100.0 for r in seed_rows), ""))
    out.append(("no required job on a fallback tier", all(r["required_fallbacks"] == 0 for r in seed_rows), ""))
    out.append(("no strict job without its one-root guarantee", all(r["strict_violated"] == 0 for r in seed_rows), ""))
    worst = max(r["max_vol_wait"] for r in seed_rows)
    out.append((f"W_max respected (voluntary wait <= {evaluate.WMAX:g})", worst <= evaluate.WMAX + 1e-6,
                f"max {worst:.2f}"))
    per_run = {}
    for j in job_rows_:
        per_run.setdefault((j["config"], j["load"], j["seed"]), []).append(j)
    out.append((f"{tasks} job rows per run", all(len(v) == tasks for v in per_run.values()),
                f"{len(per_run)} runs"))
    bad = [k for k, r in ((k, results[k]) for k in per_run)
           if statistics.mean(j["jct"] for j in per_run[k]) != r["mean_jct"]
           or statistics.mean(j["wait"] for j in per_run[k]) != r["mean_wait"]]
    out.append(("per-job JCT / wait means equal the simulator's per-run means (exact)", not bad, f"{len(bad)} differ"))
    sub = subgroup_seed_means(job_rows_)
    worst = 0.0
    for k, r in results.items():
        for g in simulate.SUBGROUPS:
            n, m = sub[k].get(g, (0, None))
            if n != r["sub"][g]["n"] or (n and m != r["sub"][g]["jct"]):
                worst = float("inf")
    out.append(("subgroup means from per_job.csv equal the simulator's subgroup stats (exact)", worst == 0.0, ""))
    stack = max(abs(r["mean_wait"] + r["mean_runtime"] - r["mean_jct"]) for r in seed_rows)
    out.append(("mean wait + mean runtime = mean JCT per run", stack < 1e-9, f"max |difference| {stack:.1e}"))
    return out


# ================================================================================================ 3 analyse
def ci95(xs):
    return 1.96 * statistics.stdev(xs) / len(xs) ** 0.5 if len(xs) > 1 else 0.0


def absolute_table(seed_rows):
    cell = by_cell(seed_rows)
    rows = []
    for ld in LOADS:
        for c in CONFIGS:
            rs = cell[(c, ld)]
            for col in MCOLS:
                xs = [r[col] for r in rs]
                rows.append({"load": ld, "config": c, "metric": col, "n": len(xs), "mean": statistics.mean(xs),
                             "median": statistics.median(xs), "std": statistics.pstdev(xs),
                             "sd_sample": statistics.stdev(xs) if len(xs) > 1 else 0.0, "ci95": ci95(xs)})
    return rows


def paired_deltas(seed_rows, col, ld):
    cell = by_cell(seed_rows)
    a, b = cell[("ours", ld)], cell[("stock-dra", ld)]
    assert [r["seed"] for r in a] == [r["seed"] for r in b], "unpaired seeds"
    return [x[col] - y[col] for x, y in zip(a, b)]


def paired_table(seed_rows, holm_orig):
    cell = by_cell(seed_rows)
    rows, pv = [], {}
    for col in MCOLS:
        for ld in LOADS:
            d = paired_deltas(seed_rows, col, ld)
            pv.setdefault(col, {})[ld] = simulate.p_value(d)
    holm2 = {col: simulate.holm(pv[col]) for col in MCOLS}
    for ld in LOADS:
        for col in MCOLS:
            d = paired_deltas(seed_rows, col, ld)
            mu, h = evaluate.ci(d)
            sm = statistics.mean(r[col] for r in cell[("stock-dra", ld)])
            om = statistics.mean(r[col] for r in cell[("ours", ld)])
            sign = -1 if META[col][2] == "lower" else 1
            orig = holm_orig.get(col, {}).get(ld)
            rows.append({"load": ld, "metric": col, "n": len(d), "stock_mean": sm, "ours_mean": om,
                         "diff_mean": mu, "ci95": h, "ci_excludes_zero": abs(mu) > h, "p": pv[col][ld],
                         "rel_change_pct": 100 * (om - sm) / sm if sm else float("nan"),
                         "better": META[col][2], "ours_better": sum(sign * x > 0 for x in d),
                         "ours_worse": sum(sign * x < 0 for x in d), "ties": sum(x == 0 for x in d),
                         "holm_original": "not in family" if orig is None else ("yes" if orig else "no"),
                         "holm_two_config": "yes" if holm2[col][ld] else "no"})
    return rows


def subgroup_seed_means(job_rows_):
    """{(config, load, seed): {subgroup: (n, mean JCT)}} with simulate.SUBGROUPS (defined from the job, so the same jobs
    in both configurations of a seed)."""
    acc = {}
    for j in job_rows_:
        t = {"tiers": j["tiers"].split("|"), "cls": j["cls"]}
        for g, member in simulate.SUBGROUPS.items():
            if member(t):
                acc.setdefault((j["config"], j["load"], j["seed"]), {}).setdefault(g, []).append(j["jct"])
    return {k: {g: (len(v), statistics.mean(v)) for g, v in gs.items()} for k, gs in acc.items()}


def subgroup_table(job_rows_):
    sub = subgroup_seed_means(job_rows_)
    n_jobs = {}
    for j in job_rows_:
        n_jobs[(j["config"], j["load"], j["seed"])] = n_jobs.get((j["config"], j["load"], j["seed"]), 0) + 1
    seeds = sorted({j["seed"] for j in job_rows_})
    rows = []
    for ld in LOADS:
        for g in simulate.SUBGROUPS:
            share = statistics.mean(100 * sub[("stock-dra", ld, s)].get(g, (0, 0))[0] / n_jobs[("stock-dra", ld, s)]
                                    for s in seeds)
            have = [s for s in seeds if sub[("stock-dra", ld, s)].get(g, (0, 0))[0]]
            st = [sub[("stock-dra", ld, s)][g][1] for s in have]
            ou = [sub[("ours", ld, s)][g][1] for s in have]
            d = [o - x for o, x in zip(ou, st)]
            mu, h = evaluate.ci(d) if d else (0.0, 0.0)
            rows.append({"load": ld, "subgroup": g, "share_pct": share, "seeds_with_members": len(have),
                         "stock_mean_jct": statistics.mean(st), "ours_mean_jct": statistics.mean(ou), "diff_mean": mu,
                         "ci95": h, "ci_excludes_zero": abs(mu) > h, "p": simulate.p_value(d),
                         "rel_change_pct": 100 * (statistics.mean(ou) - statistics.mean(st)) / statistics.mean(st),
                         "ours_better": sum(x < 0 for x in d), "post_hoc": "yes"})
    return rows


# ================================================================================================ latency
def offline_latency(samples, budget):
    """The final evaluation's latency benchmark, unchanged (evaluate.latency): policy A vs policy C."""
    md, js = evaluate.latency(SimpleNamespace(latency_samples=samples, latency_budget=budget))
    rows = []
    for key, cell in js.items():
        copies, pid = key.split(":")
        rows.append({"config": LAT_CONFIG[pid], "policy": pid, "copies": int(copies), "nodes": cell["nodes"],
                     "gpus": cell["gpus"], "queue": cell["queue"], "samples": cell["n"],
                     "place_share": cell["place_share"], "median_ms": cell["median_ms"], "p95_ms": cell["p95_ms"],
                     "max_ms": cell["max_ms"]})
    rows.sort(key=lambda r: (r["nodes"], r["config"] != "stock-dra"))
    return rows, js


def _stats(xs):
    """Same summary as controller/latency_live.py stats()."""
    xs = sorted(x for x in xs if x is not None)
    return {"n": len(xs), "median": statistics.median(xs), "p95": xs[int(0.95 * (len(xs) - 1))], "max": xs[-1]}


def live_cited():
    """Numbers CITED (not re-run) from the live runs on the kind cluster."""
    lv = json.load(open(ref_file(REF_LIVE)))
    step = lambda t: (t.get("decide_ms") or 0) + (t.get("reasons_ms") or 0) + (t.get("claim_build_ms") or 0)
    out = {"source_live": rel(ref_file(REF_LIVE)), "source_controller": rel(ref_file(REF_CONTROLLER))}
    for key, c in (("A_place", "stock-dra"), ("C_place", "ours")):
        s = lv["summary"][key]
        out[c] = {"decision_step_ms": _stats([step(t) for t in lv["raw"][key]]),
                  "api_ms": {ph: s[ph]["median"] for ph in ("snapshot_ms", "create_ms", "ungate_ms")},
                  "alloc_ms": s["alloc_s"]["median"]}
        out[c]["api_sum_ms"] = sum(out[c]["api_ms"].values()) + out[c]["alloc_ms"]
    out["kubectl_call_ms"] = lv["summary"]["kubectl_ms"]["median"]
    ctl = json.load(open(ref_file(REF_CONTROLLER)))
    rel_s = {r["id"]: r["released_after_s"] for r in ctl if r["id"][:2] in ("L4", "L5")}
    out["released_after_s"] = {"runs": rel_s, "min": min(rel_s.values()), "max": max(rel_s.values())}
    out["resync_s"] = yaml.safe_load(open(os.path.join(HERE, "controller", "config.yaml")))["resync"]
    return out


# ================================================================================================ 4 figures
LOAD_TICK = {ld: f"{ld.replace('-', ' ')}\n(mean gap {evaluate.LOADS[LOADS[ld]]:g})" for ld in LOADS}
TU = "simulation time units"


def _tint(hex_, f):
    r, g, b = (int(hex_[i:i + 2], 16) for i in (1, 3, 5))
    return "#%02X%02X%02X" % tuple(round(x + (255 - x) * f) for x in (r, g, b))


def figures(outdir, absolute, paired, seed_rows, job_rows_, subgroups, latency_rows):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch
    plt.rcParams.update({
        "font.family": "sans-serif", "font.sans-serif": ["DejaVu Sans", "Arial", "Helvetica"], "font.size": 9,
        "axes.spines.top": False, "axes.spines.right": False, "axes.edgecolor": "#666666", "axes.linewidth": 0.8,
        "axes.labelcolor": "#222222", "xtick.color": "#444444", "ytick.color": "#444444", "axes.grid": True,
        "axes.grid.axis": "y", "grid.color": "#E5E5E5", "grid.linewidth": 0.6, "axes.axisbelow": True,
        "legend.frameon": False, "svg.hashsalt": "two-config-report", "svg.fonttype": "none"})
    fdir = os.path.join(outdir, "figures")
    os.makedirs(fdir, exist_ok=True)
    made = []
    A = {(r["config"], r["load"], r["metric"]): r for r in absolute}
    P = {(r["load"], r["metric"]): r for r in paired}
    loads = list(LOADS)

    def save(fig, name, cols, rows):
        base = os.path.join(fdir, name)
        fig.savefig(base + ".png", dpi=300, bbox_inches="tight", metadata={"Software": None})
        fig.savefig(base + ".svg", bbox_inches="tight", metadata={"Date": None, "Creator": None})
        open(base + ".csv", "w").write(csv_text(cols, rows))
        plt.close(fig)
        made.append(name)

    def mark(p):
        return ("*" if p["ci_excludes_zero"] else "") + ("†" if p["holm_original"] == "yes" else "")

    def grouped(ax, metric, annotate=None):
        w, rows = 0.36, []
        for i, c in enumerate(CONFIGS):
            xs = [k + (i - 0.5) * w for k in range(len(loads))]
            m = [A[(c, ld, metric)]["mean"] for ld in loads]
            e = [A[(c, ld, metric)]["ci95"] for ld in loads]
            ax.bar(xs, m, w * 0.94, yerr=e, color=COLORS[c], label=c, capsize=3, edgecolor="white", linewidth=0.8,
                   error_kw={"elinewidth": 0.8, "ecolor": "#333333", "capthick": 0.8})
            rows += [{"load": ld, "config": c, "mean": mi, "ci95": ei, "n": A[(c, ld, metric)]["n"]}
                     for ld, mi, ei in zip(loads, m, e)]
        top = max(A[(c, ld, metric)]["mean"] + A[(c, ld, metric)]["ci95"] for c in CONFIGS for ld in loads)
        if annotate:
            for k, ld in enumerate(loads):
                p = P[(ld, metric)]
                hi = max(A[(c, ld, metric)]["mean"] + A[(c, ld, metric)]["ci95"] for c in CONFIGS)
                ax.text(k, hi + 0.03 * top, annotate(p) + (" " + mark(p) if mark(p) else ""), ha="center",
                        va="bottom", fontsize=8.5, color="#222222")
            for r in rows:
                p = P[(r["load"], metric)]
                r.update(diff_mean=p["diff_mean"], diff_ci95=p["ci95"], rel_change_pct=p["rel_change_pct"],
                         p=p["p"], holm_original=p["holm_original"], holm_two_config=p["holm_two_config"],
                         mark=mark(p))
        ax.set_xticks(range(len(loads)), [LOAD_TICK[ld] for ld in loads])
        ax.set_ylim(0, top * 1.18)
        return rows

    cols_bar = ["load", "config", "mean", "ci95", "n", "diff_mean", "diff_ci95", "rel_change_pct", "p",
                "holm_original", "holm_two_config", "mark"]
    for name, metric, ylabel, fmt in (
            ("f1_mean_jct_by_load", "mean_jct", f"mean job completion time\n({TU})",
             lambda p: f"{p['rel_change_pct']:+.1f}%"),
            ("f2_p95_jct_by_load", "p95_jct", f"p95 job completion time\n({TU})",
             lambda p: f"{p['rel_change_pct']:+.1f}%"),
            ("f3_best_tier_pct_by_load", "best_tier_pct", "multi-tier jobs on their best tier (%)",
             lambda p: f"{p['diff_mean']:+.1f} pts")):
        fig, ax = plt.subplots(figsize=(5.4, 3.3))
        rows = grouped(ax, metric, fmt)
        if metric == "best_tier_pct":
            ax.set_ylim(0, 112)
            ax.set_yticks(range(0, 101, 20))
        ax.set_ylabel(ylabel)
        ax.legend(loc="upper left", ncol=2, fontsize=8.5)
        save(fig, name, cols_bar, rows)

    # F4: CDF of per-job JCT, all seeds pooled, one file per load
    for ld in loads:
        fig, ax = plt.subplots(figsize=(4.6, 3.2))
        rows = []
        for c in CONFIGS:
            xs = sorted(j["jct"] for j in job_rows_ if j["config"] == c and j["load"] == ld)
            ys = [(i + 1) / len(xs) for i in range(len(xs))]
            ax.step(xs, ys, where="post", color=COLORS[c], lw=1.6, label=f"{c} (n = {len(xs)} jobs)")
            rows += [{"config": c, "jct": x, "cdf": y} for x, y in zip(xs, ys)]
        ax.set_xlabel(f"job completion time ({TU})")
        ax.set_ylabel("fraction of jobs with JCT ≤ x")
        ax.set_xlim(left=0)
        ax.set_ylim(0, 1.01)
        ax.grid(True, axis="both")
        ax.legend(loc="lower right", fontsize=8.5)
        save(fig, f"f4_jct_cdf_{ld}", ["config", "jct", "cdf"], rows)

    # F5: per-seed paired Δ mean JCT
    fig, ax = plt.subplots(figsize=(5.0, 3.3))
    rows, data = [], []
    for k, ld in enumerate(loads):
        d = paired_deltas(seed_rows, "mean_jct", ld)
        data.append(d)
        seeds = [r["seed"] for r in by_cell(seed_rows)[("ours", ld)]]
        rows += [{"load": ld, "seed": s, "delta_mean_jct": x} for s, x in zip(seeds, d)]
    ax.axhline(0, color="#555555", lw=0.9, ls="--", zorder=1)
    ax.boxplot(data, positions=range(len(loads)), widths=0.42, showfliers=False, patch_artist=True,
               boxprops={"facecolor": _tint(COLORS["ours"], 0.85), "edgecolor": "#555555", "linewidth": 0.8},
               medianprops={"color": "#222222", "linewidth": 1.2}, whiskerprops={"color": "#555555", "linewidth": 0.8},
               capprops={"color": "#555555", "linewidth": 0.8})
    for k, d in enumerate(data):            # deterministic jitter (golden-ratio sequence), no RNG
        jit = [((i * 0.6180339887) % 1 - 0.5) * 0.30 for i in range(len(d))]
        ax.scatter([k + j for j in jit], d, s=9, color=COLORS["ours"], alpha=0.75, linewidths=0, zorder=3)
        p = P[(loads[k], "mean_jct")]
        ax.text(k, max(d) + 1.0, f"ours better in {p['ours_better']}/{p['n']}", ha="center", va="bottom", fontsize=8)
    ax.set_xticks(range(len(loads)), [LOAD_TICK[ld] for ld in loads])
    ax.set_ylabel(f"Δ mean JCT per seed, ours − stock-dra\n({TU}; below 0 = ours faster)")
    save(fig, "f5_paired_delta_by_load", ["load", "seed", "delta_mean_jct"], rows)

    # F6: mean wait + mean runtime = mean JCT
    fig, ax = plt.subplots(figsize=(5.6, 3.4))
    rows, w = [], 0.36
    for i, c in enumerate(CONFIGS):
        xs = [k + (i - 0.5) * w for k in range(len(loads))]
        wt = [A[(c, ld, "mean_wait")]["mean"] for ld in loads]
        rt = [A[(c, ld, "mean_runtime")]["mean"] for ld in loads]
        ax.bar(xs, wt, w * 0.94, color=COLORS[c], edgecolor="white", linewidth=0.8)
        ax.bar(xs, rt, w * 0.94, bottom=wt, color=_tint(COLORS[c], 0.6), edgecolor="white", linewidth=0.8)
        for x, a, b, ld in zip(xs, wt, rt, loads):
            ax.text(x, a + b + 1.5, f"{A[(c, ld, 'mean_jct')]['mean']:.1f}", ha="center", va="bottom", fontsize=7.5)
            rows.append({"load": ld, "config": c, "mean_wait": a, "mean_runtime": b,
                         "mean_jct": A[(c, ld, "mean_jct")]["mean"]})
    ax.set_xticks(range(len(loads)), [LOAD_TICK[ld] for ld in loads])
    ax.set_ylabel(f"mean time per job ({TU})")
    top = max(r["mean_jct"] for r in rows)
    ax.set_ylim(0, top * 1.25)
    ax.legend(handles=[Patch(color=COLORS[c] if part == "wait" else _tint(COLORS[c], 0.6), label=f"{c} {part}")
                       for c in CONFIGS for part in ("wait", "runtime")], loc="upper left", ncol=2, fontsize=8)
    save(fig, "f6_wait_vs_runtime", ["load", "config", "mean_wait", "mean_runtime", "mean_jct"], rows)

    # F7: decision latency vs nodes (offline benchmark)
    if latency_rows:
        fig, ax = plt.subplots(figsize=(4.8, 3.3))
        rows = []
        for c in CONFIGS:
            rs = sorted((r for r in latency_rows if r["config"] == c), key=lambda r: r["nodes"])
            n = [r["nodes"] for r in rs]
            ax.fill_between(n, [r["median_ms"] for r in rs], [r["p95_ms"] for r in rs], color=COLORS[c], alpha=0.18,
                            linewidth=0)
            ax.plot(n, [r["median_ms"] for r in rs], marker="o", ms=4.5, lw=1.6, color=COLORS[c],
                    label=f"{c}, policy {POLICY_OF[c][0]}: median (band to p95)")
            rows += [{k: r[k] for k in ("config", "policy", "nodes", "gpus", "samples", "median_ms", "p95_ms")}
                     for r in rs]
        nodes = sorted({r["nodes"] for r in latency_rows})
        ax.set_xscale("log")
        ax.set_yscale("log")
        ax.set_xticks(nodes, [str(x) for x in nodes])
        ax.minorticks_off()
        lo = min(r["median_ms"] for r in latency_rows)
        hi = max(r["p95_ms"] for r in latency_rows)
        decades = [10.0 ** k for k in range(-3, 6) if lo / 10 < 10.0 ** k < hi * 10]
        ax.set_yticks(decades, [f"{d:g}" for d in decades])
        ax.grid(True, axis="both", which="major")
        ax.set_xlabel("cluster size (nodes, log scale)")
        ax.set_ylabel("decision-step latency (ms, log scale)")
        ax.legend(loc="upper left", fontsize=8)
        save(fig, "f7_latency_vs_nodes", ["config", "policy", "nodes", "gpus", "samples", "median_ms", "p95_ms"], rows)

    # F8: subgroups, high load (post hoc)
    fig, ax = plt.subplots(figsize=(5.0, 2.8))
    sg = [r for r in subgroups if r["load"] == "high"]
    ys = list(range(len(sg)))[::-1]
    ax.axvline(0, color="#555555", lw=0.9, ls="--")
    ax.errorbar([r["diff_mean"] for r in sg], ys, xerr=[r["ci95"] for r in sg], fmt="o", ms=5, color=COLORS["ours"],
                ecolor=COLORS["ours"], elinewidth=1.2, capsize=3)
    ax.set_yticks(ys, [f"{SUBGROUP_LABEL[r['subgroup']]}\n({r['share_pct']:.0f}% of jobs)" for r in sg])
    ax.grid(True, axis="x")
    ax.grid(False, axis="y")
    ax.set_xlabel(f"Δ mean JCT, ours − stock-dra ({TU}; 95% CI)")
    save(fig, "f8_subgroups", ["load", "subgroup", "share_pct", "seeds_with_members", "diff_mean", "ci95", "p"],
         [{k: r[k] for k in ("load", "subgroup", "share_pct", "seeds_with_members", "diff_mean", "ci95", "p")}
          for r in sg])

    # F9: co-location per load (two panels, same % scale)
    fig, axes = plt.subplots(1, 2, figsize=(8.0, 3.2))
    rows = []
    for ax, metric, ylabel in ((axes[0], "multi_gpu_one_root_pct", "multi-GPU jobs with all GPUs\non one PCIe root (%)"),
                               (axes[1], "gpu_nic_same_root_pct", "NIC jobs with GPUs and NIC\non one PCIe root (%)")):
        rs = grouped(ax, metric, lambda p: f"{p['diff_mean']:+.1f} pts")
        ax.set_ylim(0, 112)
        ax.set_yticks(range(0, 101, 20))
        ax.set_ylabel(ylabel)
        rows += [{"metric": metric, **r} for r in rs]
    axes[0].legend(loc="upper left", ncol=2, fontsize=8)
    fig.tight_layout(w_pad=2.0)
    save(fig, "f9_colocation_by_load", ["metric"] + cols_bar, rows)
    return made


# ================================================================================================ 5 summaries
def _p(p):
    return "<0.001" if p < 0.001 else f"{p:.3f}"


def _f(x, d):
    return f"{x:,.{d}f}" if abs(x) >= 1000 else f"{x:.{d}f}"


CAPTIONS = {
    "f1_mean_jct_by_load": "Mean job completion time per load (mean over seeds, 95% CI); label = relative change of "
                           "ours vs stock-dra; * = paired CI excludes 0, † = Holm-significant in the original "
                           "5-configuration family.",
    "f2_p95_jct_by_load": "95th-percentile JCT per load (per-run p95, averaged over seeds; 95% CI); marks as F1.",
    "f3_best_tier_pct_by_load": "Share of multi-tier jobs placed on their best tier (95% CI); label = paired difference "
                                "in percentage points; marks as F1.",
    "f4_jct_cdf_medium": "CDF of per-job JCT, medium load, all seeds pooled (job count in the legend).",
    "f4_jct_cdf_high": "CDF of per-job JCT, high load, all seeds pooled.",
    "f4_jct_cdf_very-high": "CDF of per-job JCT, very-high load, all seeds pooled.",
    "f5_paired_delta_by_load": "Per-seed paired difference in mean JCT (ours − stock-dra); box = quartiles, dots = "
                               "seeds, dashed line = no difference.",
    "f6_wait_vs_runtime": "Mean wait + mean runtime = mean JCT, per configuration and load: where the gain comes from.",
    "f7_latency_vs_nodes": "Offline decision-step latency vs cluster size (median, band to p95), log-log; policy A "
                           "(stock-dra's wait/fall-back rule) vs policy C (ours), both with the frag_aware claim build.",
    "f8_subgroups": "Post hoc: paired Δ mean JCT per job subgroup at high load (95% CI).",
    "f9_colocation_by_load": "Multi-GPU jobs on one PCIe root (left) and NIC jobs with GPUs and NIC on one root "
                             "(right), per load (95% CI); label = paired difference in points.",
}


def model_facts(job_rows_):
    """Model parameters for the text, read from the code / the raw data (never typed in)."""
    from scoring.inventory import COST, PERF_MODEL_COST
    from strictness.common import C_BY_CLASS
    classes = sorted({j["cls"] for j in job_rows_})
    base = [j["base_runtime"] for j in job_rows_]
    return {"c": {c: C_BY_CLASS[c] for c in classes},
            "nic_cross_ratio": PERF_MODEL_COST["gpu_nic"]["cross_root"] / COST["gpu_nic"]["same_root"],
            "gpus": len(simulate._inv0().gpus), "nodes": len(simulate._inv0().nodes),
            "base_min": min(base), "base_max": max(base)}


def summary_md(a, setting, absolute, paired, subgroups, latency_rows, live, holm_agree, made, checks_ok, n_repro,
               mf):
    A = {(r["config"], r["load"], r["metric"]): r for r in absolute}
    P = {(r["load"], r["metric"]): r for r in paired}
    L = []
    L.append("# Two-configuration evaluation: stock-dra vs ours\n\n"
             "Every number below is computed by `two_config_report.py` from this folder's raw data "
             "(`raw/per_seed.csv`, `raw/per_job.csv`) or, where marked *cited*, read from the named reference file.\n")
    L.append("\n## Setting\n\n| item | value |\n|---|---|\n"
             + "".join(f"| {k} | {v} |\n" for k, v in (
                 ("configurations", "; ".join(f"**{c}** = policy {POLICY_OF[c]} + scorer {ARMS[CONFIGS[c]][1]}"
                                              for c in CONFIGS)),
                 ("cluster", f"the {mf['nodes']} plain nodes of topology.yaml, {mf['gpus']} GPUs (mock: the example "
                             "DRA driver's devices)"),
                 ("jobs per run", setting["tasks"]),
                 ("seeds", f"{setting['seeds_first']}–{setting['seeds_last']} (evaluation seeds, run once)"),
                 ("loads (mean inter-arrival gap)", ", ".join(f"{ld} {g:g}" for ld, g in setting["loads"].items())),
                 ("performance model", "on (runtime = base × factor(c, placement quality); c per class)"),
                 ("W_max", f"{setting['wmax']:g}"),
                 ("estimation noise", f"σ = {setting['sigma']:g}, bias {setting['bias']:g}, c-scale "
                                      f"{setting['c_scale']:g}"),
                 ("reproduction", f"{n_repro} shared numbers equal to {setting['reference']} (see "
                                  "reproduction_check.md)"),
                 ("time unit", f"abstract simulation time units (job base runtimes in this run: "
                               f"{mf['base_min']:.1f}–{mf['base_max']:.1f})"))))
    # headline
    j = {ld: P[(ld, "mean_jct")] for ld in LOADS}
    t = {ld: P[(ld, "best_tier_pct")] for ld in LOADS}
    L.append("\n## Headline (primary metric: mean JCT; marks from the original pre-registered family)\n\n"
             + "".join(f"- **{ld}**: mean JCT {_f(j[ld]['stock_mean'], 1)} → {_f(j[ld]['ours_mean'], 1)} "
                       f"({j[ld]['rel_change_pct']:+.1f}%, Δ {j[ld]['diff_mean']:+.2f} ± {j[ld]['ci95']:.2f}, "
                       f"p {_p(j[ld]['p'])}, Holm original: {j[ld]['holm_original']}; ours better in "
                       f"{j[ld]['ours_better']}/{j[ld]['n']} seeds); best tier {t[ld]['diff_mean']:+.1f} points.\n"
                       for ld in LOADS))
    # absolute
    L.append("\n## Absolute values per load\n\nMean over seeds (median; population std, as in the reference "
             "tables). JCT, wait, runtime, makespan in simulation time units.\n")
    for ld in LOADS:
        L.append(f"\n### {ld} (mean gap {setting['loads'][ld]:g})\n\n| metric | stock-dra | ours |\n|---|---|---|\n")
        for col in MCOLS:
            d = META[col][3]
            cells = [f"{_f(A[(c, ld, col)]['mean'], d)} ({_f(A[(c, ld, col)]['median'], d)}; "
                     f"{_f(A[(c, ld, col)]['std'], d)})" for c in CONFIGS]
            L.append(f"| {META[col][4]} | " + " | ".join(cells) + " |\n")
    # paired
    L.append("\n## Paired comparison (ours − stock-dra, same seeds)\n\nΔ = mean of the per-seed differences ± 95% CI "
             "(1.96·sd/√n); Δ % = relative change of the means; p = paired two-sided z test (`simulate.p_value`); "
             "**Holm (a) original** = the final evaluation's marks, 5 configurations, pre-registered, primary "
             "(tested only for mean JCT, p95 JCT, best tier); **Holm (b) 2-config** = Holm across the three loads "
             "per metric, post hoc; k/n = seeds where ours is better (ties excluded).\n")
    if not holm_agree:
        L.append("\nNote: the reference's two tables (vs default DRA, vs ours) disagree on a Holm mark.\n")
    for ld in LOADS:
        L.append(f"\n### {ld}\n\n| metric | better | Δ ± 95% CI | Δ % | p | Holm (a) original | Holm (b) 2-config, "
                 "post hoc | ours better |\n|---|---|---|---|---|---|---|---|\n")
        for col in MCOLS:
            p, d = P[(ld, col)], META[col][3] + 1
            star = " *" if p["ci_excludes_zero"] else ""
            L.append(f"| {META[col][4]} | {p['better']} | {p['diff_mean']:+.{d}f} ± {p['ci95']:.{d}f}{star} | "
                     f"{p['rel_change_pct']:+.1f}% | {_p(p['p'])} | {p['holm_original']} | {p['holm_two_config']} | "
                     f"{p['ours_better']}/{p['n']} |\n")
    # subgroups
    L.append("\n## Subgroups (post hoc)\n\nSubgroups are defined from the job (its tier ladder and class), so they are "
             "the same jobs in both configurations of a seed. Mean JCT over seeds where the subgroup is non-empty; "
             "Δ = ours − stock-dra ± 95% CI.\n\n| load | subgroup | share of jobs % | seeds | stock-dra | ours | "
             "Δ ± 95% CI | Δ % | p |\n|---|---|---|---|---|---|---|---|---|\n")
    for r in subgroups:
        L.append(f"| {r['load']} | {r['subgroup']} | {r['share_pct']:.1f} | {r['seeds_with_members']} | "
                 f"{r['stock_mean_jct']:.1f} | {r['ours_mean_jct']:.1f} | {r['diff_mean']:+.2f} ± {r['ci95']:.2f}"
                 f"{' *' if r['ci_excludes_zero'] else ''} | {r['rel_change_pct']:+.1f}% | {_p(r['p'])} |\n")
    # latency
    L.append("\n## Scheduling latency of the decision step\n\n")
    if latency_rows:
        L.append("**Offline** (re-run in this folder; `evaluate.latency`, unchanged): policy decide → frag_aware "
                 "ranking → claim built (enforce.scored_claim + tier trim) → JSON, on synthetic clusters of copies of "
                 "the lab's plain nodes, ~60% of GPUs busy, FIFO queue of 4 jobs per copy; one process, wall clock. "
                 "No Kubernetes API calls, no allocator. The stock-dra row runs policy A through the same controller "
                 "step: stock Kubernetes has no such step (the scheduler's DRA allocator does first fit), so it shows "
                 "the cost of the wait/fall-back rule, not of kube-scheduler.\n\n| configuration | nodes | GPUs | "
                 "samples | median ms | p95 ms | max ms |\n|---|---|---|---|---|---|---|\n"
                 + "".join(f"| {r['config']} (policy {POLICY_OF[r['config']][0]}) | {r['nodes']} | {r['gpus']} | "
                           f"{r['samples']} | {r['median_ms']:.2f} | {r['p95_ms']:.2f} | {r['max_ms']:.2f} |\n"
                           for r in latency_rows))
    else:
        L.append("Offline benchmark skipped in this run (`--skip-latency`).\n")
    s, o = live["stock-dra"], live["ours"]
    L.append(f"\n**Live** (*cited*, not re-run: `{live['source_live']}`; kind cluster, 10 placements each): decision "
             f"step (decide + reasons + claim build) median {o['decision_step_ms']['median']:.1f} ms / p95 "
             f"{o['decision_step_ms']['p95']:.1f} ms for ours, {s['decision_step_ms']['median']:.1f} / "
             f"{s['decision_step_ms']['p95']:.1f} ms for policy A. The Kubernetes calls around it (cluster snapshot "
             f"{o['api_ms']['snapshot_ms']:.0f} ms, claim create {o['api_ms']['create_ms']:.0f} ms, ungate "
             f"{o['api_ms']['ungate_ms']:.0f} ms, gate removed → allocated {o['alloc_ms']:.0f} ms; medians, ours) "
             f"add up to ≈{o['api_sum_ms'] / 1000:.1f} s; one kubectl call through the lab's docker-exec transport "
             f"costs {live['kubectl_call_ms']:.0f} ms.\n\n"
             f"End-to-end (*cited*, `{live['source_controller']}`, scenarios L4/L5, immediate fall-back): pod created "
             f"→ scheduling gate removed in {live['released_after_s']['min']:.1f}–{live['released_after_s']['max']:.1f}"
             f" s. This time is almost entirely outside the decision step (≈{o['decision_step_ms']['median']:.1f} ms): "
             f"Kubernetes API calls via the docker-exec kubectl transport (≈{o['api_sum_ms'] / 1000:.1f} s per "
             f"placement) plus waiting for the controller's next reconcile pass (resync every {live['resync_s']} s); "
             "the released-at timestamp has whole-second precision.\n")
    # figures
    L.append("\n## Figures (`figures/`, PNG 300 dpi + SVG + CSV of the plotted data)\n\n"
             + "".join(f"- `{m}`: {CAPTIONS[m]}\n" for m in made))
    # limitations
    u = {ld: P[(ld, "util_pct")] for ld in LOADS}
    sig_up = [ld for ld in LOADS if u[ld]["ci_excludes_zero"] and u[ld]["diff_mean"] > 0]
    sig_dn = [ld for ld in LOADS if u[ld]["ci_excludes_zero"] and u[ld]["diff_mean"] < 0]
    util_txt = ("GPU utilisation: no significant gain at any load" if not sig_up else
                f"GPU utilisation is significantly higher at {', '.join(sig_up)}")
    if sig_dn:
        util_txt += f"; it is significantly LOWER for ours at {', '.join(sig_dn)} (" + ", ".join(
            f"{ld} {u[ld]['diff_mean']:+.2f} ± {u[ld]['ci95']:.2f} points" for ld in sig_dn) + ")"
    L.append("\n## Limitations\n\n"
             "- Simulation with a performance model: runtime = base × factor(c, placement quality), with ASSUMED "
             "per-class sensitivities c (" + ", ".join(f"{k} {v:g}" for k, v in mf["c"].items())
             + "; `strictness/common.py` C_BY_CLASS) and an illustrative cost table (GPU-NIC across roots = "
             f"{mf['nic_cross_ratio']:.2f} × same root; `scoring/cost_table.yaml`). The gains scale with these "
             "assumptions; they are not measured GPU speed-ups.\n"
             "- Mock GPUs: the cluster is the example DRA driver's devices on kind; no real GPU workload was run.\n"
             f"- {util_txt}. No utilisation gain is claimed.\n"
             "- Throughput = jobs / (last completion − first arrival) = 60 / that window, so it mirrors the makespan "
             "and is not independent evidence. Utilisation uses the same window (the code's definition, unchanged "
             "from the final evaluation).\n"
             "- \"Slowdown\" follows the code's definition (JCT / base runtime, as in earlier result files); the plan's "
             "runtime / base runtime is reported separately as \"runtime stretch\".\n"
             "- \"ours\" combines two changes (policy C and the frag_aware scorer); this two-configuration comparison "
             "cannot split their contributions (the final evaluation's other arms address that).\n"
             "- Subgroups and the two-configuration Holm family are post hoc; the original 5-configuration Holm marks "
             "are the primary ones.\n"
             f"- One small cluster ({mf['gpus']} GPUs), {setting['tasks']} jobs per run, {setting['seeds_last'] + 1} "
             "seeds.\n")
    if not checks_ok:
        L.append("\n**WARNING: an internal check failed (see reproduction_check.md).**\n")
    return "".join(L)


def key_numbers(paired, absolute, subgroups, latency_rows, live, holm_orig):
    P = {(r["load"], r["metric"]): r for r in paired}
    src = "tables/paired.csv"
    per = lambda col, field: {ld: P[(ld, col)][field] for ld in LOADS}
    kn = {
        "sign_convention": "Δ = ours − stock-dra; for JCT negative = ours faster",
        "mean_jct": {"value": {ld: {"stock-dra": P[(ld, "mean_jct")]["stock_mean"],
                                    "ours": P[(ld, "mean_jct")]["ours_mean"]} for ld in LOADS},
                     "source": "tables/absolute.csv (metric=mean_jct, column=mean)"},
        "mean_jct_change_pct": {"value": per("mean_jct", "rel_change_pct"), "source": f"{src} (mean_jct, rel_change_pct)"},
        "mean_jct_delta": {"value": {ld: {"mean": P[(ld, "mean_jct")]["diff_mean"], "ci95": P[(ld, "mean_jct")]["ci95"],
                                          "p": P[(ld, "mean_jct")]["p"]} for ld in LOADS},
                           "source": f"{src} (mean_jct)"},
        "mean_jct_seeds_ours_better": {"value": {ld: f"{P[(ld, 'mean_jct')]['ours_better']}/{P[(ld, 'mean_jct')]['n']}"
                                                 for ld in LOADS}, "source": f"{src} (mean_jct, ours_better)"},
        "p95_jct_change_pct": {"value": per("p95_jct", "rel_change_pct"), "source": f"{src} (p95_jct, rel_change_pct)"},
        "p95_jct_delta": {"value": {ld: {"mean": P[(ld, "p95_jct")]["diff_mean"], "ci95": P[(ld, "p95_jct")]["ci95"],
                                         "p": P[(ld, "p95_jct")]["p"]} for ld in LOADS}, "source": f"{src} (p95_jct)"},
        "best_tier_gain_pts": {"value": per("best_tier_pct", "diff_mean"), "source": f"{src} (best_tier_pct, diff_mean)"},
        "mean_wait_delta": {"value": per("mean_wait", "diff_mean"), "source": f"{src} (mean_wait, diff_mean)"},
        "mean_runtime_delta": {"value": per("mean_runtime", "diff_mean"), "source": f"{src} (mean_runtime, diff_mean)"},
        "multi_gpu_one_root_gain_pts": {"value": per("multi_gpu_one_root_pct", "diff_mean"),
                                        "source": f"{src} (multi_gpu_one_root_pct, diff_mean)"},
        "gpu_nic_same_root_gain_pts": {"value": per("gpu_nic_same_root_pct", "diff_mean"),
                                       "source": f"{src} (gpu_nic_same_root_pct, diff_mean)"},
        "util_pct_delta": {"value": {ld: {"mean": P[(ld, "util_pct")]["diff_mean"], "ci95": P[(ld, "util_pct")]["ci95"]}
                                     for ld in LOADS}, "source": f"{src} (util_pct)"},
        "holm_original": {"value": holm_orig, "source": f"{rel(ref_file(REF_EVAL))} (vs_default.ours.*.holm; "
                                                        "5-configuration family, pre-registered)"},
        "holm_two_config": {"value": {col: {ld: P[(ld, col)]["holm_two_config"] == "yes" for ld in LOADS}
                                      for col in MCOLS}, "source": f"{src} (holm_two_config; post hoc)"},
        "subgroups_high_delta": {"value": {r["subgroup"]: {"mean": r["diff_mean"], "ci95": r["ci95"]}
                                           for r in subgroups if r["load"] == "high"},
                                 "source": "tables/subgroups.csv (load=high; post hoc)"},
        "live_decision_step_ms": {"value": {c: live[c]["decision_step_ms"] for c in CONFIGS},
                                  "source": f"{live['source_live']} (cited)"},
        "live_release_s": {"value": {"min": live["released_after_s"]["min"], "max": live["released_after_s"]["max"]},
                           "source": f"{live['source_controller']} (L4/L5 released_after_s; cited)"},
    }
    if latency_rows:
        kn["offline_latency_ms"] = {"value": {f"{r['config']}@{r['nodes']}": {"median": r["median_ms"],
                                                                              "p95": r["p95_ms"], "n": r["samples"]}
                                              for r in latency_rows}, "source": "tables/latency.csv"}
    return kn


def _git(*args):
    try:
        return subprocess.run(["git", *args], cwd=HERE, capture_output=True, text=True, timeout=20).stdout.strip()
    except Exception:
        return ""


def code_hash():
    files = sorted(["simulate.py", "evaluate.py", "two_config_report.py", "topology.yaml"]
                   + [rel(p) for p in glob.glob(os.path.join(HERE, "strictness", "*.py"))]
                   + [rel(p) for p in glob.glob(os.path.join(HERE, "scoring", "*.py"))])
    h = hashlib.sha256()
    for f in files:
        h.update(f.encode() + b"\0" + open(os.path.join(HERE, f), "rb").read() + b"\0")
    return h.hexdigest(), files


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as f:
        f.write(text)


def repro_md(rows, setting, det, checks, holm_agree, stopped):
    bad = [r for r in rows if not r["equal"]]
    L = [f"# Reproduction check\n\nReference: `{setting['reference']}` (final evaluation). Every number it stores for "
         "stock-dra (\"default DRA\") and ours, recomputed from this run's `raw/per_seed.csv` exactly as "
         "`evaluate.simulation()` computes it, compared with `==` (no tolerance). Latency is excluded.\n\n"
         f"**Result: {'PASS' if rows and not bad else ('SKIPPED' if not rows else 'FAIL')}** — "
         f"{len(rows) - len(bad)}/{len(rows)} equal.\n"]
    if stopped:
        L.append("\n**STOPPED: shared numbers differ from the reference; no tables, figures or summaries were "
                 "written.**\n")
    if not rows:
        L.append(f"\nNot comparable: this run uses {setting['seeds_last'] + 1} seeds × {setting['tasks']} jobs; the "
                 "reference uses 50 × 60.\n")
    L.append(f"\nHolm marks of ours vs stock-dra are identical in the reference's two tables (vs default DRA, vs ours): "
             f"{'yes' if holm_agree else 'NO'}.\n")
    if rows:
        L.append("\n| load | scope | metric | statistic | reference | this run | equal |\n|---|---|---|---|---|---|---|\n"
                 + "".join(f"| {r['load']} | {r['scope']} | {r['metric']} | {r['stat']} | {r['ref']!r} | {r['got']!r} "
                           f"| {'yes' if r['equal'] else '**NO**'} |\n" for r in rows))
    L.append("\n## Determinism\n\n")
    if det:
        L.append(f"The simulation was run {len(det)} times in fresh worker pools; SHA-256 of the raw CSVs "
                 "(per_seed + per_job) per run:\n\n| run | sha256 | identical to run 1 |\n|---|---|---|\n"
                 + "".join(f"| {i + 1} | `{h}` | {'yes' if h == det[0] else '**NO**'} |\n" for i, h in enumerate(det)))
    else:
        L.append("Not run.\n")
    if checks:
        L.append("\n## Internal checks (raw data)\n\n| check | result | detail |\n|---|---|---|\n"
                 + "".join(f"| {c} | {'PASS' if ok else '**FAIL**'} | {d} |\n" for c, ok, d in checks))
    return "".join(L)


# ================================================================================================ main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--configs", default="stock-dra,ours", help="must be stock-dra,ours (the only two supported)")
    ap.add_argument("--outdir", default=None, help="default results/two-config-<stamp>/ (must not exist)")
    ap.add_argument("--seeds", type=int, default=50, help="evaluation seeds 0..N-1 (1 <= N <= 50); 50 = report run")
    ap.add_argument("--tasks", type=int, default=60)
    ap.add_argument("--procs", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--repeats", type=int, default=2, help="extra simulation runs for the determinism check")
    ap.add_argument("--skip-latency", action="store_true")
    ap.add_argument("--latency-samples", type=int, default=200)
    ap.add_argument("--latency-budget", type=float, default=60.0)
    ap.add_argument("--no-figures", action="store_true")
    a = ap.parse_args(argv)
    configs = a.configs.split(",")
    if configs != list(CONFIGS):
        ap.error(f"--configs must be {','.join(CONFIGS)}")
    if not 1 <= a.seeds <= 50:
        ap.error("--seeds must be in 1..50 (evaluation seeds 0-49 only)")
    t0 = time.time()
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    out = os.path.abspath(a.outdir or os.path.join(HERE, "results", f"two-config-{stamp}"))
    if os.path.exists(out) and os.listdir(out):
        sys.exit(f"refusing to overwrite {out}")
    os.makedirs(out, exist_ok=True)
    full = a.seeds == FULL["seeds"] and a.tasks == FULL["tasks"]
    ref_path = ref_file(REF_EVAL)
    ref = json.load(open(ref_path))
    setting = {"configs": {c: {"arm": CONFIGS[c], "policy": ARMS[CONFIGS[c]][0], "scorer": ARMS[CONFIGS[c]][1]}
                           for c in CONFIGS},
               "loads": {ld: evaluate.LOADS[LOADS[ld]] for ld in LOADS}, "seeds_first": 0, "seeds_last": a.seeds - 1,
               "tasks": a.tasks, "wmax": evaluate.WMAX, "perf_model": True, "sigma": 0.0, "bias": 1.0, "c_scale": 1.0,
               "reference": rel(ref_path)}
    assert ref["args"]["seeds"] == 50 and ref["args"]["tasks"] == 60 and \
        {LOADS[k]: v for k, v in setting["loads"].items()} == ref["loads"], "reference setting changed"

    # ---- 1 reproduce
    print(f"== simulation ({len(configs)} configurations x {len(LOADS)} loads x {a.seeds} seeds)", flush=True)
    results = simulate_all(configs, a.seeds, a.tasks, a.procs)
    seeds_rows, jobs = raw_rows(results, configs, a.seeds)
    seed_txt, job_txt = csv_text(SEED_COLS, seeds_rows), csv_text(JOB_COLS, jobs)
    write_text(os.path.join(out, "raw", "per_seed.csv"), seed_txt)
    write_text(os.path.join(out, "raw", "per_job.csv"), job_txt)
    seed_rows = read_csv(os.path.join(out, "raw", "per_seed.csv"))          # everything below uses the files
    job_rows_ = read_csv(os.path.join(out, "raw", "per_job.csv"))
    repro = compare_to_reference(ref["simulation"], seed_rows) if full else []
    holm_orig, holm_agree = original_holm(ref["simulation"])
    checks = internal_checks(results, seed_rows, job_rows_, a.tasks)
    if repro and not all(r["equal"] for r in repro):
        write_text(os.path.join(out, "reproduction_check.md"), repro_md(repro, setting, [], checks, holm_agree, True))
        print(f"STOP: reproduction differs from {rel(ref_path)}; see {rel(out)}/reproduction_check.md")
        return 2
    det = [hashlib.sha256((seed_txt + job_txt).encode()).hexdigest()]
    for k in range(a.repeats):
        print(f"== determinism repeat {k + 1}/{a.repeats}", flush=True)
        again = raw_rows(simulate_all(configs, a.seeds, a.tasks, a.procs), configs, a.seeds)
        det.append(hashlib.sha256((csv_text(SEED_COLS, again[0]) + csv_text(JOB_COLS, again[1])).encode()).hexdigest())
    write_text(os.path.join(out, "reproduction_check.md"), repro_md(repro, setting, det, checks, holm_agree, False))
    if len(set(det)) != 1:
        print("STOP: the simulation is not deterministic; see reproduction_check.md")
        return 3
    checks_ok = all(ok for _, ok, _ in checks)
    print(f"reproduction: {'PASS' if repro else 'SKIPPED (not 50 x 60)'} ({len(repro)} numbers); determinism PASS "
          f"({len(det)} runs); internal checks {'PASS' if checks_ok else 'FAIL'}", flush=True)

    # ---- 3 analyse (raw CSVs only)
    absolute = absolute_table(seed_rows)
    paired = paired_table(seed_rows, holm_orig)
    subgroups = subgroup_table(job_rows_)
    write_text(os.path.join(out, "tables", "absolute.csv"),
               csv_text(["load", "config", "metric", "n", "mean", "median", "std", "sd_sample", "ci95"], absolute))
    write_text(os.path.join(out, "tables", "paired.csv"), csv_text(list(paired[0]), paired))
    write_text(os.path.join(out, "tables", "subgroups.csv"), csv_text(list(subgroups[0]), subgroups))
    latency_rows = []
    if not a.skip_latency:
        print("== offline latency benchmark", flush=True)
        latency_rows, lat_js = offline_latency(a.latency_samples, a.latency_budget)
        write_text(os.path.join(out, "tables", "latency.csv"), csv_text(list(latency_rows[0]), latency_rows))
        write_text(os.path.join(out, "raw", "latency.json"), json.dumps(lat_js, indent=1))
    live = live_cited()

    # ---- 4 figures
    made = [] if a.no_figures else figures(out, absolute, paired, seed_rows, job_rows_, subgroups, latency_rows)

    # ---- 5 summaries
    write_text(os.path.join(out, "summary.md"),
               summary_md(a, setting, absolute, paired, subgroups, latency_rows, live, holm_agree, made, checks_ok,
                          len(repro), model_facts(job_rows_)))
    write_text(os.path.join(out, "key_numbers.json"),
               json.dumps({"setting": setting, **key_numbers(paired, absolute, subgroups, latency_rows, live,
                                                              holm_orig)}, indent=1))
    chash, files = code_hash()
    cfg_hash = hashlib.sha256(json.dumps(setting, sort_keys=True).encode()).hexdigest()
    backup = os.path.expanduser("~/dra-lab-pre-cleanup-20261129.tar.gz")
    head, dirty = _git("rev-parse", "HEAD"), _git("status", "--porcelain")
    cmd = "python3 two_config_report.py " + " ".join(argv if argv is not None else sys.argv[1:])
    write_text(os.path.join(out, "README.md"),
               f"# two-config-{os.path.basename(out).replace('two-config-', '')}\n\n"
               f"Created {datetime.datetime.now():%Y-%m-%d %H:%M:%S} in {time.time() - t0:.0f} s"
               f"{'' if full else ' — PARTIAL run (not 50 seeds x 60 jobs): not for the report'}.\n\n"
               f"- command: `{cmd.strip()}` (from `~/dra-lab`, with `.venv/bin/python`)\n"
               f"- git commit: `{head or 'unknown'}` on branch `{_git('rev-parse', '--abbrev-ref', 'HEAD')}`"
               f"{f' (working tree has {len(dirty.splitlines())} uncommitted changes)' if dirty else ''}\n"
               f"- backup: `{backup if os.path.exists(backup) else 'none found'}`\n"
               f"- config hash (sha256 of the setting JSON): `{cfg_hash}`\n"
               f"- code hash (sha256 over {len(files)} files: {', '.join(files)}): `{chash}`\n"
               f"- reference: `{rel(ref_path)}`; live latency cited from `{live['source_live']}` and "
               f"`{live['source_controller']}`\n\nSetting:\n\n```json\n{json.dumps(setting, indent=1)}\n```\n\n"
               "Contents: `reproduction_check.md`, `raw/` (per_seed.csv, per_job.csv, latency.json), `tables/` "
               "(absolute, paired, subgroups, latency), `figures/` (f1-f9: .png 300 dpi, .svg, .csv), `summary.md`, "
               "`key_numbers.json`.\n")
    print(f"saved {rel(out)}/ ({time.time() - t0:.0f} s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
