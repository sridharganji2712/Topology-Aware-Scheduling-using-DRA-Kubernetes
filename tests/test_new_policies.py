"""FU5 (D+, queue-aware E[wait]) and FU6 (F_r, randomized ski-rental) unit tests."""
import pytest

import simulate
from scoring.inventory import Gpu, Inventory, Placement
from strictness import POLICIES, Cfg, Place, Wait
from strictness.common import expected_wait
from strictness.completion_q import expected_wait_q


def inv_x(used=("gpu-2",)):
    gpus = [Gpu("x", "gpu-0", "A", 0), Gpu("x", "gpu-1", "B", 1), Gpu("x", "gpu-2", "A", 2), Gpu("x", "gpu-3", "B", 3)]
    return Inventory(gpus, [], {("x", u) for u in used}), {g.name: g for g in gpus}


def job(jid=1, tiers=("root", "node"), arrived=0.0, est=50.0, c=0.4, locality="preferred", u=0.5):
    return {"id": jid, "gpus": 2, "needs_nic": False, "locality": locality, "tiers": list(tiers), "arrived": arrived,
            "est": est, "c": c, "base": est, "q_ref": [1.0, 0.4][:len(tiers)], "u": u}


# ------------------------------------------------------------------ FU5: D+
@pytest.mark.parametrize("ends", [(10.0, 30.0), (5.0, 12.0), (200.0, 300.0)])
@pytest.mark.parametrize("k", [0, 1])
def test_dq_equals_d_without_jobs_ahead(ends, k):
    inv, g = inv_x(used=("gpu-2", "gpu-3"))
    running = [(ends[0], Placement("x", [g["gpu-2"]], None)), (ends[1], Placement("x", [g["gpu-3"]], None))]
    e_d, _ = expected_wait(inv, job(), k, 0.0, running, 120.0)
    e_q, _ = expected_wait_q(inv, job(), k, 0.0, running, [], 120.0, 0.5)
    assert e_q == e_d


def test_dq_waits_longer_when_a_job_ahead_needs_the_same_root():
    # root A: gpu-0 free, gpu-2 frees at t=10; root B: gpu-1 free, gpu-3 used until t=100.
    inv, g = inv_x(used=("gpu-2", "gpu-3"))
    running = [(10.0, Placement("x", [g["gpu-2"]], None)), (100.0, Placement("x", [g["gpu-3"]], None))]
    ahead = [job(jid=0, tiers=("root",), locality="required", est=20.0)]   # also needs 2 GPUs on one root
    e_d, _ = expected_wait(inv, job(), 0, 0.0, running, 120.0)
    e_q, _ = expected_wait_q(inv, job(), 0, 0.0, running, ahead, 120.0, 0.5)
    assert e_d == pytest.approx(10.0)
    # the job ahead takes root A at t=10 and holds it for 20 x factor(0.4, 1.0) = 20 -> root A free again at t=30
    assert e_q > e_d and e_q == pytest.approx(30.0)


def test_dq_decision_uses_the_queue():
    inv, g = inv_x(used=("gpu-2", "gpu-3"))
    running = [(10.0, Placement("x", [g["gpu-2"]], None)), (100.0, Placement("x", [g["gpu-3"]], None))]
    j = job()
    # D ignores the queue: wait 10 + 50 = 60 < fall back now 0 + 80 -> Wait(10).
    assert POLICIES["completion"].decide(j, 0.0, inv, running, Cfg()) == Wait(10.0)
    # D+ with a 60-unit job ahead that takes root A at t=10 until t=70: wait 70 + 50 = 120 > 80 -> fall back now.
    long_ahead = [job(jid=0, tiers=("root",), locality="required", est=60.0)]
    assert POLICIES["completion_q"].decide(j, 0.0, inv, running, Cfg(), long_ahead) == Place(1)


# ------------------------------------------------------------------ FU6: F_r
def test_fr_threshold_in_range():
    import random
    from strictness.skirental_rand import rand_threshold
    rng = random.Random(7)
    for b in (0.5, 30.0, 123.4):
        for _ in range(10000):
            x = rand_threshold(b, rng.random())
            assert 0.0 <= x <= b
    assert rand_threshold(30.0, 0.0) == 0.0 and rand_threshold(30.0, 1.0) == pytest.approx(30.0)


def test_fr_mean_threshold_is_b_over_e_minus_1():
    import math
    import random
    from strictness.skirental_rand import rand_threshold
    rng = random.Random(20261122)
    n = 100_000
    mean = sum(rand_threshold(1.0, rng.random()) for _ in range(n)) / n
    assert abs(mean - 1 / (math.e - 1)) <= 0.005, mean


def test_fr_b_zero_falls_back_immediately():
    inv, g = inv_x(used=("gpu-2", "gpu-3"))
    running = [(10.0, Placement("x", [g["gpu-2"]], None))]
    for u in (0.0, 0.3, 0.99):
        assert POLICIES["skirental_rand"].decide(job(est=0.0, u=u), 0.0, inv, running, Cfg()) == Place(1)


def test_fr_waits_until_its_random_threshold():
    import math
    inv, g = inv_x(used=("gpu-2", "gpu-3"))
    running = [(100.0, Placement("x", [g["gpu-2"]], None))]
    x = 30.0 * math.log(1 + (math.e - 1) * 0.5)          # B = 50 * (1.6 - 1.0) = 30, u = 0.5 -> x ~ 18.6
    d = POLICIES["skirental_rand"].decide(job(u=0.5), 0.0, inv, running, Cfg())
    assert isinstance(d, Wait) and d.until == pytest.approx(x)
    assert POLICIES["skirental_rand"].decide(job(u=0.5), x + 1e-6, inv, running, Cfg()) == Place(1)


def test_fr_u_is_seeded_per_job():
    import random
    inv0 = simulate._inv0()
    a = simulate.enrich(simulate.workload(30, 4.0, random.Random(5), inv0), 5, inv0, True)
    b = simulate.enrich(simulate.workload(30, 4.0, random.Random(5), inv0), 5, inv0, True, sigma=1.0, bias=2.0)
    assert [j["u"] for j in a] == [j["u"] for j in b] and len({j["u"] for j in a}) == len(a)


def test_fr_runs_in_the_simulator_and_respects_guards():
    for s in range(3):
        r = simulate.run_one(dict(policy="skirental_rand", cfg={"wmax": 60.0}, inter=4.0, perf=True, sigma=0.0,
                                  bias=1.0, c_scale=1.0, seed=s, tasks=40))
        assert r["required_fallbacks"] == 0 and r["strict_violated"] == 0 and r["max_vol_wait"] <= 60.0 + 1e-6


def test_dq_runs_in_the_simulator_and_respects_guards():
    for s in range(3):
        r = simulate.run_one(dict(policy="completion_q", cfg={"wmax": 60.0}, inter=4.0, perf=True, sigma=0.0, bias=1.0,
                                  c_scale=1.0, seed=s, tasks=40))
        assert r["required_fallbacks"] == 0 and r["strict_violated"] == 0 and r["max_vol_wait"] <= 60.0 + 1e-6
