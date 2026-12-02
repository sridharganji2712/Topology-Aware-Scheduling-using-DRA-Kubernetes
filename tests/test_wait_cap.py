"""Policy E (completion_q_cap): C with a break-even cap on voluntary waiting."""
import random

import pytest

import simulate
from scoring.inventory import PERF_MODEL_COST, cost_overrides
from strictness import POLICIES, Cfg


def episodes(seeds=range(1000, 1006)):
    inv0 = simulate._inv0()
    for load, inter in simulate.LOADS.items():
        for s in seeds:
            yield load, s, inv0, simulate.enrich(simulate.workload(60, inter, random.Random(s), inv0), s, inv0, True)


@pytest.fixture(scope="module")
def perf():
    with cost_overrides(PERF_MODEL_COST):
        yield


def test_huge_k_is_policy_c(perf):
    """A cap that never binds leaves C's decisions unchanged, seed by seed."""
    for load, s, inv0, tasks in episodes():
        c = simulate.run_policy(POLICIES["completion_q"].decide, tasks, inv0, s, Cfg())
        e = simulate.run_policy(POLICIES["completion_q_cap"].decide, tasks, inv0, s, Cfg(cap_k=1e9))
        assert e == c, (load, s)


def test_k_zero_never_waits_while_it_could_fall_back(perf):
    """k = 0: whenever C would wait for tier 0 while tier 1 is feasible, E falls back at once."""
    more = 0
    for load, s, inv0, tasks in episodes():
        c = simulate.run_policy(POLICIES["completion_q"].decide, tasks, inv0, s, Cfg())
        e = simulate.run_policy(POLICIES["completion_q_cap"].decide, tasks, inv0, s, Cfg(cap_k=0.0))
        assert e["placed_pct"] == 100.0 and e["required_fallbacks"] == 0 and e["strict_violated"] == 0
        assert e["max_vol_wait"] == 0.0, (load, s)   # never waits while some tier is feasible
        more += e["fallbacks"] > c["fallbacks"]
    assert more > 0                                  # the cap really changes behaviour somewhere


@pytest.mark.parametrize("k", [0.25, 1.0, 2.0])
def test_guards_hold(perf, k):
    for load, s, inv0, tasks in episodes(range(1000, 1004)):
        r = simulate.run_policy(POLICIES["completion_q_cap"].decide, tasks, inv0, s, Cfg(cap_k=k))
        assert r["placed_pct"] == 100.0
        assert r["max_vol_wait"] <= 120.0 + 1e-6
        assert r["required_fallbacks"] == 0 and r["strict_violated"] == 0
