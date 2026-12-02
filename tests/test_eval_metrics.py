"""Evaluation additions to the simulator (2026-11-29): baseline scorers inside a tier (Cfg.scorer) and the metrics
util_pct (GPU-time busy / GPU-time available), stranded_gpus (mean free GPUs no queued job can use) and throughput.
Window for all three: first arrival -> last completion."""
import random

import pytest

import simulate
from scoring.inventory import PERF_MODEL_COST, cost_overrides
from strictness import POLICIES, Cfg


def hand_tasks():
    """Plain nodes: n1 8 GPUs (4 on :00, 4 on :80), n2 4 on :00, n3 one GPU on each of :00 :10 :80 :90.
    t=0    a: 8 GPUs (node tier only)  -> fills n1, runs 100
    t=0.1  b: 4 GPUs, required (root)  -> fills n2 :00, runs 100
    t=0.2  c: 4 GPUs, required (root)  -> no root has 4 free; n3's 4 free GPUs (one per root) are useless to it
    t=100  a ends, c takes a root on n1 and runs 100 -> last completion at 200."""
    t = lambda i, g, loc, arr: {"id": i, "gpus": g, "needs_nic": False, "locality": loc, "arrive": arr, "dur": 100.0}
    return [t(0, 8, "preferred", 0.0), t(1, 4, "required", 0.1), t(2, 4, "required", 0.2)]


def test_hand_scenario_stranded_util_throughput():
    inv0 = simulate._inv0()
    assert len(inv0.gpus) == 16
    tasks = simulate.enrich(hand_tasks(), 0, inv0, False)
    assert [j["tiers"] for j in tasks] == [["node"], ["root"], ["root"]]
    r = simulate.run_policy(POLICIES["immediate"].decide, tasks, inv0, 0, Cfg())
    assert r["makespan"] == 200.0 and r["placed_pct"] == 100.0
    # c waits 0.2 -> 100 while n3's 4 GPUs are free and useless to it; nothing is stranded otherwise
    assert r["stranded_gpus"] == pytest.approx(4 * (100.0 - 0.2) / 200.0)
    # busy GPU-time: a 8 x 100 + b 4 x 100 + c 4 x 100 = 1600 of 16 x 200
    assert r["util_pct"] == pytest.approx(100 * 1600 / 3200)
    assert r["throughput"] == pytest.approx(3 / 200)


def test_nothing_stranded_without_a_queue():
    inv0 = simulate._inv0()
    t = lambda i, arr: {"id": i, "gpus": 2, "needs_nic": False, "locality": "preferred", "arrive": arr, "dur": 10.0}
    tasks = simulate.enrich([t(0, 0.0), t(1, 50.0)], 0, inv0, False)     # never two jobs at once
    r = simulate.run_policy(POLICIES["immediate"].decide, tasks, inv0, 0, Cfg())
    assert r["stranded_gpus"] == 0.0
    assert r["util_pct"] == pytest.approx(100 * (2 * 10 + 2 * 10) / (16 * 60))


def test_util_matches_gpu_time_with_perf_model_off():
    """Perf model off: actual runtime = base, so busy GPU-time = sum(gpus x dur) exactly."""
    inv0 = simulate._inv0()
    for s in range(5):
        for load, inter in simulate.LOADS.items():
            raw = simulate.workload(60, inter, random.Random(s), inv0)
            r = simulate.run_policy(POLICIES["completion_q"].decide, simulate.enrich(raw, s, inv0, False), inv0, s,
                                    Cfg())
            want = 100 * sum(t["gpus"] * t["dur"] for t in raw) / (16 * (r["makespan"] - raw[0]["arrive"]))
            assert r["util_pct"] == pytest.approx(want, rel=1e-9), (load, s)
            assert 0 <= r["stranded_gpus"] <= 16


@pytest.mark.parametrize("scorer", ["dra_default", "best_fit"])
def test_baseline_scorers_inside_a_tier(scorer):
    """Policy A with a baseline scorer: every job placed, every required job keeps its one-root guarantee, the run is
    reproducible, and the placements really differ from frag_aware on some episodes."""
    inv0, differs = simulate._inv0(), 0
    with cost_overrides(PERF_MODEL_COST):
        for s in range(6):
            for load, inter in simulate.LOADS.items():
                tasks = simulate.enrich(simulate.workload(60, inter, random.Random(s), inv0), s, inv0, True)
                r = simulate.run_policy(POLICIES["immediate"].decide, tasks, inv0, s, Cfg(scorer=scorer))
                again = simulate.run_policy(POLICIES["immediate"].decide, tasks, inv0, s, Cfg(scorer=scorer))
                fa = simulate.run_policy(POLICIES["immediate"].decide, tasks, inv0, s, Cfg())
                assert r == again
                assert r["placed_pct"] == 100.0
                assert r["strict_violated"] == 0 and r["required_fallbacks"] == 0
                differs += r["mean_quality"] != fa["mean_quality"] or r["mean_jct"] != fa["mean_jct"]
    assert differs > 0


def test_unknown_scorer_is_an_error():
    inv0 = simulate._inv0()
    tasks = simulate.enrich(hand_tasks(), 0, inv0, False)
    with pytest.raises(KeyError):
        simulate.run_policy(POLICIES["immediate"].decide, tasks, inv0, 0, Cfg(scorer="nope"))
