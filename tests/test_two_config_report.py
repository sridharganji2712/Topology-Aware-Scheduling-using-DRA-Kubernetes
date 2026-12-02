"""two_config_report.py (2026-11-30): the reproduction-equality function, the raw CSV schema and row counts, and that
the paired Δ in tables/paired.csv equals the Δ recomputed from raw/per_seed.csv."""
import csv
import glob
import os
import random
import statistics

import pytest

import evaluate
import simulate
import two_config_report as tcr
from scoring.inventory import PERF_MODEL_COST, cost_overrides
from strictness import POLICIES, Cfg


# ------------------------------------------------------------------------------------------- reproduction equality
def fake_runs(seeds=6, seed=1):
    """Per-seed simulator-like results for the two arms, built with the evaluation's own keys."""
    rng = random.Random(seed)
    keys = [k for k, _, _ in evaluate.METRICS]
    return {ld: {arm: [{k: rng.uniform(1, 500) for k in keys} for _ in range(seeds)]
                 for arm in tcr.CONFIGS.values()} for ld in tcr.LOADS.values()}


def reference_from(runs):
    """A reference "simulation" block computed by evaluate.py's OWN functions (agg as in simulation(), paired_block)."""
    sim = {}
    for ld, rr in runs.items():
        agg = {arm: {m: [statistics.mean(r[m] for r in rs), statistics.pstdev(r[m] for r in rs)]
                     for m, _, _ in evaluate.METRICS} for arm, rs in rr.items()}
        _, j1 = evaluate.paired_block(rr, "default DRA", ["ours"])
        _, j2 = evaluate.paired_block(rr, "ours", ["default DRA"])
        sim[ld] = {"agg": agg, "vs_default": j1, "vs_ours": j2}
    return sim


def seed_rows_from(runs):
    return [{"config": tcr.CONFIG_OF_ARM[arm], "load": tcr.LOAD_OF_KEY[ld], "seed": s,
             **{tcr.COL_OF_KEY[k]: v for k, v in r.items()}}
            for ld, rr in runs.items() for arm, rs in rr.items() for s, r in enumerate(rs)]


def test_reproduction_equal_when_computed_like_evaluate():
    runs = fake_runs()
    rows = tcr.compare_to_reference(reference_from(runs), seed_rows_from(runs))
    per_load = 2 * 2 * len(evaluate.METRICS) + 2 * (2 * len(evaluate.PAIRED) + len(evaluate.HOLM))
    assert len(rows) == 3 * per_load
    assert all(r["equal"] for r in rows)


def test_reproduction_detects_a_tiny_change():
    """A 1e-12 relative change in ONE seed's value (far below any printed precision) must be reported. (A single ulp
    can vanish in the mean's rounding, so the test uses 1e-12.)"""
    runs = fake_runs()
    ref = reference_from(runs)
    rows = seed_rows_from(runs)
    victim = next(r for r in rows if r["config"] == "ours" and r["load"] == "high" and r["seed"] == 3)
    victim["mean_jct"] *= 1 + 1e-12
    bad = [r for r in tcr.compare_to_reference(ref, rows) if not r["equal"]]
    assert bad and all(r["load"] == "high" and r["metric"] == "mean_jct" for r in bad)
    assert {r["scope"] for r in bad} >= {"ours", "ours − stock-dra", "stock-dra − ours"}


def test_reproduction_detects_reference_change():
    runs = fake_runs()
    ref = reference_from(runs)
    ref["medium"]["vs_default"]["ours"]["tier1_pct"]["p"] *= 1.0000001
    bad = [r for r in tcr.compare_to_reference(ref, seed_rows_from(runs)) if not r["equal"]]
    assert [(r["load"], r["scope"], r["metric"], r["stat"]) for r in bad] == \
        [("medium", "ours − stock-dra", "best_tier_pct", "paired p")]


def test_original_holm_reads_the_reference():
    ref = tcr.json.load(open(tcr.ref_file(tcr.REF_EVAL)))["simulation"]
    marks, agree = tcr.original_holm(ref)
    assert agree
    assert set(marks) == {"mean_jct", "p95_jct", "best_tier_pct"}
    assert all(set(v) == set(tcr.LOADS) for v in marks.values())


def test_keep_jobs_changes_nothing_else():
    inv0 = simulate._inv0()
    with cost_overrides(PERF_MODEL_COST):
        for s in (0, 7):
            tasks = simulate.enrich(simulate.workload(60, 4.0, random.Random(s), inv0), s, inv0, True)
            for pol, sc in (("immediate", "dra_default"), ("completion_q", "frag_aware")):
                plain = simulate.run_policy(POLICIES[pol].decide, tasks, inv0, s, Cfg(wmax=120.0, scorer=sc))
                full = simulate.run_policy(POLICIES[pol].decide, tasks, inv0, s, Cfg(wmax=120.0, scorer=sc),
                                           keep_jobs=True)
                jobs = full.pop("jobs")
                assert full == plain
                assert len(jobs) == 60 and [j["id"] for j in jobs] == list(range(60))
                assert statistics.mean(j["jct"] for j in jobs) == plain["mean_jct"]


# ------------------------------------------------------------------------------------------- output folder
def read(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def check_folder(out, seeds, tasks):
    with open(os.path.join(out, "raw", "per_seed.csv"), newline="") as f:
        assert next(csv.reader(f)) == tcr.SEED_COLS
    with open(os.path.join(out, "raw", "per_job.csv"), newline="") as f:
        assert next(csv.reader(f)) == tcr.JOB_COLS
    seed_rows = tcr.read_csv(os.path.join(out, "raw", "per_seed.csv"))
    job_rows = tcr.read_csv(os.path.join(out, "raw", "per_job.csv"))
    assert len(seed_rows) == len(tcr.CONFIGS) * len(tcr.LOADS) * seeds
    assert {(r["config"], r["load"], r["seed"]) for r in seed_rows} == \
        {(c, ld, s) for c in tcr.CONFIGS for ld in tcr.LOADS for s in range(seeds)}
    per_run = {}
    for j in job_rows:
        per_run.setdefault((j["config"], j["load"], j["seed"]), []).append(j["job_id"])
    assert len(per_run) == len(seed_rows)
    assert all(sorted(v) == list(range(tasks)) for v in per_run.values())
    paired = read(os.path.join(out, "tables", "paired.csv"))
    assert len(paired) == len(tcr.LOADS) * len(tcr.MCOLS)
    for p in paired:
        d = tcr.paired_deltas(seed_rows, p["metric"], p["load"])
        assert float(p["diff_mean"]) == statistics.mean(d), (p["load"], p["metric"])
        assert float(p["ci95"]) == evaluate.ci(d)[1]
        assert float(p["p"]) == simulate.p_value(d)
    return seed_rows, job_rows


def test_small_run_end_to_end(tmp_path):
    out = str(tmp_path / "tc")
    assert tcr.main(["--seeds", "2", "--repeats", "1", "--skip-latency", "--no-figures", "--procs", "2",
                     "--outdir", out]) == 0
    check_folder(out, 2, 60)
    text = open(os.path.join(out, "reproduction_check.md")).read()
    assert "SKIPPED" in text and "**FAIL**" not in text and "**NO**" not in text
    assert "PARTIAL" in open(os.path.join(out, "README.md")).read()


def test_refuses_seeds_outside_0_49():
    with pytest.raises(SystemExit):
        tcr.main(["--seeds", "51", "--outdir", "unused"])
    with pytest.raises(SystemExit):
        tcr.main(["--configs", "greedy,ours", "--outdir", "unused"])


def latest_full_run():
    for d in sorted(glob.glob(os.path.join(tcr.HERE, "results", "two-config-*")), reverse=True):
        readme = os.path.join(d, "README.md")
        if os.path.exists(readme) and "PARTIAL" not in open(readme).read():
            return d
    return None


@pytest.mark.skipif(latest_full_run() is None, reason="no full results/two-config-* run yet")
def test_latest_full_run():
    out = latest_full_run()
    check_folder(out, 50, 60)
    text = open(os.path.join(out, "reproduction_check.md")).read()
    assert "**Result: PASS**" in text and "**NO**" not in text and "**FAIL**" not in text
