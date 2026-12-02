"""Rule 4 of plan 07: the arms still in the code must not change. Re-running E1 (50 seeds x 60 tasks, both loads) must
give exactly the aggregates stored in the reference reports, under their OLD labels:
  A, B (old D)            vs results/strictness-20261122-134924.json
  A, B (old D), C (old D+) vs results/strictness-20261122-144220.json
(The old B, C, F and F_r - delay, expected_wait, skirental, skirental_rand - were removed on 2026-11-28.) ~30 s."""
import argparse
import json
import os

import simulate

# new label -> label in the reference report
REFS = {"strictness-20261122-134924.json": {"A": "A", "B": "D"},
        "strictness-20261122-144220.json": {"A": "A", "B": "D", "C": "D+"}}


def test_e1_kept_arms_unchanged():
    assert [x[0] for x in simulate.ARMS_E1] == ["A", "B", "C"]
    a = argparse.Namespace(seeds=50, tasks=60, procs=max(1, (os.cpu_count() or 2) - 1), perf_model="on", sigma=0.0,
                           bias=1.0, c_scale=1.0, wmax=120.0)
    _, js = simulate.compare(simulate.ARMS_E1, a, simulate.setting(a, perf=True, sigma=0.0, bias=1.0, c_scale=1.0))
    for fname, labels in REFS.items():
        ref = json.load(open(os.path.join(simulate.HERE, "results", fname)))["results"]["E1"]
        for load in ("medium", "high"):
            for new, old in labels.items():
                for k, v in ref[load]["agg"][old].items():
                    assert list(js[load]["agg"][new][k]) == v, (fname, load, new, old, k)
