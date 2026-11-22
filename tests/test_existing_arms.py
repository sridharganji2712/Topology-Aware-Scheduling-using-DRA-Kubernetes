"""Rule 4 of plan 07: existing arms must not change. Re-running E1 for A, B, C, D, F (50 seeds x 60 tasks, both loads)
must give exactly the aggregates stored in results/strictness-20261122-134924.json (~30 s)."""
import argparse
import json
import os

import simulate

REF = os.path.join(simulate.HERE, "results", "strictness-20261122-134924.json")
OLD_ARMS = ["A", "B(5)", "B(10)", "B(20)", "C(0.005)", "C(0.01)", "C(0.02)", "D", "F"]


def test_e1_existing_arms_unchanged():
    ref = json.load(open(REF))["results"]["E1"]
    arms = [x for x in simulate.ARMS_E1 if x[0] in OLD_ARMS]
    assert [x[0] for x in arms] == OLD_ARMS
    a = argparse.Namespace(seeds=50, tasks=60, procs=max(1, (os.cpu_count() or 2) - 1), perf_model="on", sigma=0.0,
                           bias=1.0, c_scale=1.0, wmax=120.0)
    _, js = simulate.compare(arms, a, simulate.setting(a, perf=True, sigma=0.0, bias=1.0, c_scale=1.0))
    for load in ("medium", "high"):
        for arm in OLD_ARMS:
            for k, v in ref[load]["agg"][arm].items():
                assert list(js[load]["agg"][arm][k]) == v, (load, arm, k)
