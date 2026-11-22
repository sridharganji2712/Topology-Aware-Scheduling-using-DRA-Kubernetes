"""Reproducibility guard (plan rule 4 / E5): with --perf-model off --policy immediate, simulate.py must reproduce
results/scoring-20261104-151349.md exactly (except line 3, the timestamp)."""
import argparse
import os

import simulate

REF = os.path.join(simulate.HERE, "results", "scoring-20261104-151349.md")


def _strip3(path):
    return [l for i, l in enumerate(open(path).read().splitlines()) if i != 2]


def test_legacy_report_identical(tmp_path):
    new = simulate.legacy_main(argparse.Namespace(seeds=50, tasks=60), str(tmp_path))
    assert _strip3(new) == _strip3(REF)


def test_cli_default_mode_is_legacy(tmp_path):
    simulate.main(["--perf-model", "off", "--policy", "immediate", "--outdir", str(tmp_path), "--seeds", "2", "--tasks", "10"])
    files = os.listdir(tmp_path)
    assert any(f.startswith("scoring-") and f.endswith(".md") for f in files), files
    assert not any(f.startswith("strictness-") for f in files)


def test_new_engine_equals_legacy_engine():
    """Policy A + perf model off in the new timer engine == legacy run(frag_aware), seed by seed (15 seeds x 2 loads)."""
    n, mism = simulate.engine_equivalence(argparse.Namespace(seeds=15, tasks=60))
    assert n == 30 and not mism, mism
