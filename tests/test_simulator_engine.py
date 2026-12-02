"""The simulator engine (simulate.run_policy / run_policy_steps). Split out of the former tests/test_rl_engine.py in
cleanup P2 (2026-11-29); the RL tests of that file went to bin/rl/tests/ with the rest of RL.

  1. Every kept policy that existed before the engine change (A, B, C) gives per-seed results identical to the
     pre-change engine (tests/legacy_engine.py) on every metric that engine reports; the evaluation metrics added
     on 2026-11-29 are the only extra keys.
  2. area (the integral of jobs in the system over time) == the sum of all JCTs, for A and C.
E1 setting (perf model on, sigma = 0, W_max = 120), both loads; the full 50-seed rule-4 check is test_existing_arms.py.
"""
import random

import pytest

import simulate
from legacy_engine import run_policy as legacy_run_policy
from scoring.inventory import PERF_MODEL_COST, cost_overrides
from strictness import POLICIES, Cfg

SEEDS = range(6)
LOADS = list(simulate.LOADS.items())
NEW_KEYS = {"util_pct", "stranded_gpus", "throughput"}     # evaluation metrics added on 2026-11-29


def episodes():
    inv0 = simulate._inv0()
    for load, inter in LOADS:
        for s in SEEDS:
            yield load, s, inv0, simulate.enrich(simulate.workload(60, inter, random.Random(s), inv0), s, inv0, True)


def drain(decide, tasks, inv0, seed, cfg):
    """Run the engine generator to the end (the kept policies never pause). -> (result, area)."""
    gen = simulate.run_policy_steps(decide, tasks, inv0, seed, cfg)
    try:
        next(gen)
    except StopIteration as stop:
        return stop.value
    raise AssertionError("a kept policy paused the engine")


@pytest.fixture(scope="module")
def perf():
    with cost_overrides(PERF_MODEL_COST):
        yield


@pytest.mark.parametrize("pol", ["immediate", "completion", "completion_q"])
def test_existing_arms_identical_to_legacy_engine(perf, pol):
    """Every metric the old engine reports is identical; the only difference is the added evaluation metrics."""
    for load, s, inv0, tasks in episodes():
        new = simulate.run_policy(POLICIES[pol].decide, tasks, inv0, s, Cfg())
        old = legacy_run_policy(POLICIES[pol].decide, tasks, inv0, s, Cfg())
        assert {k: new[k] for k in old} == old, (pol, load, s)
        assert set(new) - set(old) == NEW_KEYS


def test_area_equals_sum_of_jct(perf):
    for load, s, inv0, tasks in episodes():
        for decide in (POLICIES["immediate"].decide, POLICIES["completion_q"].decide):
            r, area = drain(decide, tasks, inv0, s, Cfg())
            assert r["placed_pct"] == 100.0
            assert area == pytest.approx(r["mean_jct"] * len(tasks), rel=1e-9, abs=1e-6), (load, s)
