"""Plan 11 P2: the steppable engine (simulate.run_policy_steps) and policy D's decision rule (strictness/rl.py).

  1. Every existing arm (A, B, C) gives per-seed results identical to the pre-P2 engine (tests/legacy_engine.py) on
     every metric that engine reports (the 2026-11-29 evaluation metrics are the only added keys).
  2. Training (train_decide + an agent answering the pauses) == evaluation (make_decide(same agent)), per seed.
  3. A scripted "always FALL_BACK" agent == arm A, per seed (the dilemma hook is wired to the right state).
  4. A scripted "always WAIT" agent: W_max respected, no required job on a fallback tier, every job placed.
  5. area (the RL reward integral) == the sum of all JCTs; run_policy refuses a policy that asks.
E1 setting (perf model on, sigma = 0, W_max = 120), both loads; the full 50-seed rule-4 check is test_existing_arms.py.
"""
import random

import pytest

import simulate
from legacy_engine import run_policy as legacy_run_policy
from scoring.inventory import PERF_MODEL_COST, cost_overrides
from strictness import POLICIES, Cfg
from strictness import rl

SEEDS = range(6)
LOADS = list(simulate.LOADS.items())


def episodes():
    inv0 = simulate._inv0()
    for load, inter in LOADS:
        for s in SEEDS:
            yield load, s, inv0, simulate.enrich(simulate.workload(60, inter, random.Random(s), inv0), s, inv0, True)


def drive(decide, tasks, inv0, seed, cfg, agent):
    """Run the steppable engine, answering every pause with agent(ctx). -> (result, area, number of pauses)."""
    gen = simulate.run_policy_steps(decide, tasks, inv0, seed, cfg)
    n, action = 0, None
    try:
        ctx = next(gen)
        while True:
            n += 1
            ctx = gen.send(agent(ctx))
    except StopIteration as stop:
        result, area = stop.value
    return result, area, n


def mixed(ctx):
    """A deterministic agent that uses both actions: wait for jobs with an even id while they waited < 30."""
    j = ctx["job"]
    return rl.WAIT if j["id"] % 2 == 0 and ctx["now"] - j["arrived"] < 30 else rl.FALL_BACK


@pytest.fixture(scope="module")
def perf():
    with cost_overrides(PERF_MODEL_COST):
        yield


NEW_KEYS = {"util_pct", "stranded_gpus", "throughput"}     # evaluation metrics added on 2026-11-29


@pytest.mark.parametrize("pol", ["immediate", "completion", "completion_q"])
def test_existing_arms_identical_to_legacy_engine(perf, pol):
    """Every metric the old engine reports is identical; the only difference is the added evaluation metrics."""
    for load, s, inv0, tasks in episodes():
        new = simulate.run_policy(POLICIES[pol].decide, tasks, inv0, s, Cfg())
        old = legacy_run_policy(POLICIES[pol].decide, tasks, inv0, s, Cfg())
        assert {k: new[k] for k in old} == old, (pol, load, s)
        assert set(new) - set(old) == NEW_KEYS


def test_training_equals_evaluation(perf):
    pauses = 0
    for load, s, inv0, tasks in episodes():
        train, _, n = drive(rl.train_decide, tasks, inv0, s, Cfg(), mixed)
        pauses += n
        ev = simulate.run_policy(rl.make_decide(lambda job, now, inv, running, cfg, ahead:
                                                mixed({"job": job, "now": now})), tasks, inv0, s, Cfg())
        assert train == ev, (load, s)
    assert pauses > 0                                # the agent was really asked


def test_always_fall_back_equals_arm_a(perf):
    for load, s, inv0, tasks in episodes():
        a = simulate.run_policy(POLICIES["immediate"].decide, tasks, inv0, s, Cfg())
        fb, _, n = drive(rl.train_decide, tasks, inv0, s, Cfg(), lambda ctx: rl.FALL_BACK)
        assert fb == a, (load, s)
        assert simulate.run_policy(rl.make_decide(lambda *_: rl.FALL_BACK), tasks, inv0, s, Cfg()) == a


@pytest.mark.parametrize("wmax", [60.0, 120.0])
def test_always_wait_respects_guards(perf, wmax):
    cfg, waited_once = Cfg(wmax=wmax), False
    for load, s, inv0, tasks in episodes():
        r, _, n = drive(rl.train_decide, tasks, inv0, s, cfg, lambda ctx: rl.WAIT)
        waited_once |= n > 0
        assert r["placed_pct"] == 100.0, (load, s)
        assert r["max_vol_wait"] <= wmax + 1e-6, (load, s, r["max_vol_wait"])
        assert r["required_fallbacks"] == 0 and r["strict_violated"] == 0, (load, s)
    assert waited_once


def test_pause_context_is_the_dilemma(perf):
    seen = []

    def agent(ctx):
        j, inv, cfg = ctx["job"], ctx["inv"], ctx["cfg"]
        seen.append(rl.is_dilemma(j, ctx["now"], cfg, rl.feasible_tiers(inv, j)) and j["locality"] == "preferred"
                    and ctx["ahead"] == ctx["queue"][:ctx["queue"].index(j)])
        return mixed(ctx)
    for load, s, inv0, tasks in episodes():
        drive(rl.train_decide, tasks, inv0, s, Cfg(), agent)
    assert seen and all(seen)


def test_area_equals_sum_of_jct(perf):
    for load, s, inv0, tasks in episodes():
        for decide, agent in ((POLICIES["immediate"].decide, None), (POLICIES["completion_q"].decide, None),
                              (rl.train_decide, mixed)):
            r, area, _ = drive(decide, tasks, inv0, s, Cfg(), agent)
            assert r["placed_pct"] == 100.0
            assert area == pytest.approx(r["mean_jct"] * len(tasks), rel=1e-9, abs=1e-6), (load, s)


def test_run_policy_refuses_a_policy_that_asks(perf):
    _, s, inv0, tasks = next(e for e in episodes() if e[0] == "high")
    with pytest.raises(RuntimeError, match="Ask"):
        simulate.run_policy(rl.train_decide, tasks, inv0, s, Cfg())
