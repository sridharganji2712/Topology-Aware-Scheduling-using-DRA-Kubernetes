"""Phase 2: performance model, policies, guards, expected wait, determinism (plan §7.1).

Hand-built inventory used by most tests (one node "x", default cost table: same root 25, crossing roots 10):
    root A: gpu-0 (free), gpu-2 (used by a running job)
    root B: gpu-1 (free)
A 2-GPU job: tier "root" is infeasible now (no root has 2 free GPUs); tier "node" is feasible with
{gpu-0@A, gpu-1@B}, quality 10/25 = 0.4. When the running job releases gpu-2, root A has 2 free GPUs (tier 1).
"""
import pytest

import simulate
from scoring.inventory import Gpu, Inventory, Placement
from strictness import POLICIES, Cfg, Place, Wait, factor, is_wait
from strictness.completion import expected_wait          # policy B's E[wait] (each policy file has its own copy)


def inv_x(used=("gpu-2",)):
    gpus = [Gpu("x", "gpu-0", "A", 0), Gpu("x", "gpu-1", "B", 1), Gpu("x", "gpu-2", "A", 2)]
    return Inventory(gpus, [], {("x", u) for u in used}), {g.name: g for g in gpus}


def job(tiers=("root", "node"), arrived=0.0, est=50.0, c=0.4, locality="preferred"):
    return {"id": 1, "gpus": 2, "needs_nic": False, "locality": locality, "tiers": list(tiers), "arrived": arrived,
            "est": est, "c": c, "base": est, "q_ref": [1.0, 0.4][:len(tiers)]}


def running_at(g, end):
    return [(end, Placement("x", [g["gpu-2"]], None))]


# ------------------------------------------------------------------ performance model
@pytest.mark.parametrize("q", [0.1, 0.4, 0.65, 1.0])
def test_factor_c0_is_1(q):
    assert factor(0.0, q) == 1.0


@pytest.mark.parametrize("c", [0.0, 0.1, 0.3, 0.4, 1.0])
def test_factor_q1_is_1(c):
    assert factor(c, 1.0) == pytest.approx(1.0)


def test_factor_worked():
    assert factor(0.4, 0.4) == pytest.approx(1.6)


# ------------------------------------------------------------------ A
def test_a_never_waits_when_a_tier_is_feasible():
    inv, g = inv_x()
    assert POLICIES["immediate"].decide(job(), 0.0, inv, running_at(g, 10.0), Cfg()) == Place(1)
    inv2, _ = inv_x(used=())
    assert POLICIES["immediate"].decide(job(), 0.0, inv2, [], Cfg()) == Place(0)
    full, _ = inv_x(used=("gpu-0", "gpu-1", "gpu-2"))
    assert is_wait(POLICIES["immediate"].decide(job(), 0.0, full, [], Cfg()))


# ------------------------------------------------------------------ D (plan §7.1 numbers)
def test_d_waits_when_tier1_frees_soon():
    inv, g = inv_x()
    # wait: 10 + 50 * 1.0 = 60  <  fall back: 0 + 50 * 1.6 = 80
    assert POLICIES["completion"].decide(job(), 0.0, inv, running_at(g, 10.0), Cfg()) == Wait(10.0)


def test_d_falls_back_when_tier1_frees_late():
    inv, g = inv_x()
    # wait: 40 + 50 = 90  >  fall back: 80
    assert POLICIES["completion"].decide(job(), 0.0, inv, running_at(g, 40.0), Cfg()) == Place(1)


# ------------------------------------------------------------------ guards
@pytest.mark.parametrize("pol", sorted(POLICIES))
def test_required_job_never_falls_back(pol):
    inv, g = inv_x()                              # tier "root" infeasible, a node-wide placement would exist
    j = job(tiers=("root",), locality="required")
    for now in (0.0, 50.0, 119.0, 120.0, 500.0):
        d = POLICIES[pol].decide(j, now, inv, running_at(g, 1000.0), Cfg())
        assert d != Place(1) and is_wait(d), (pol, now, d)


@pytest.mark.parametrize("pol", sorted(POLICIES))
def test_every_policy_places_at_wmax(pol):
    inv, g = inv_x()                              # tier 1 frees only far in the future; tier 2 feasible
    cfg = Cfg(wmax=120.0)
    assert POLICIES[pol].decide(job(est=1000.0), 120.0, inv, running_at(g, 1000.0), cfg) == Place(1)


@pytest.mark.parametrize("pol", ["completion", "completion_q"])
def test_voluntary_wait_gets_a_timer_by_wmax(pol):
    inv, g = inv_x()
    cfg = Cfg(wmax=120.0)
    d = POLICIES[pol].decide(job(est=1000.0), 0.0, inv, running_at(g, 110.0), cfg)
    if is_wait(d):
        assert d.until is not None and d.until <= 120.0


# ------------------------------------------------------------------ E[wait] replay
def test_expected_wait_replay():
    gpus = [Gpu("x", "gpu-0", "A", 0), Gpu("x", "gpu-1", "B", 1), Gpu("x", "gpu-2", "A", 2), Gpu("x", "gpu-3", "B", 3)]
    inv = Inventory(gpus, [], {("x", "gpu-1"), ("x", "gpu-2"), ("x", "gpu-3")})
    g = {x.name: x for x in gpus}
    running = [(12.0, Placement("x", [g["gpu-2"]], None)),     # frees root A's 2nd GPU at t=12 -> tier 1 feasible
               (5.0, Placement("x", [g["gpu-3"]], None)),      # t=5: root B gets 1 GPU only -> still infeasible
               (30.0, Placement("x", [g["gpu-1"]], None))]
    e, at = expected_wait(inv, job(), 0, 0.0, running, 120.0)
    assert e == pytest.approx(12.0) and at is not None
    e2, at2 = expected_wait(inv, job(), 0, 0.0, running, 10.0)  # capped: nothing in time
    assert e2 == 10.0 and at2 is None
    e3, _ = expected_wait(inv, job(), 1, 0.0, running, 120.0)    # tier 2: gpu-0 + gpu-3 at t=5
    assert e3 == pytest.approx(5.0)


# ------------------------------------------------------------------ simulator: determinism, timers, guard holds
def _spec(pol, seed, **kw):
    s = dict(policy=pol, cfg={}, inter=4.0, perf=True, sigma=0.0, bias=1.0, c_scale=1.0, seed=seed, tasks=40)
    s.update(kw)
    return s


def test_determinism_same_seed_same_result():
    specs = [_spec(p, s) for p in ("completion_q", "completion") for s in range(3)]
    assert simulate.run_grid(specs, 1) == simulate.run_grid(specs, 1) == simulate.run_grid(specs, 2)


def test_a_sets_no_timers_and_d_uses_them():
    a = [simulate.run_one(_spec("immediate", s)) for s in range(5)]
    d = [simulate.run_one(_spec("completion", s)) for s in range(5)]
    assert all(r["wakeups"] == 0 for r in a)
    assert sum(r["wakeups"] for r in d) > 0


@pytest.mark.parametrize("pol", sorted(POLICIES))
def test_simulated_runs_respect_guards(pol):
    for s in range(5):
        r = simulate.run_one(_spec(pol, s, cfg={"wmax": 60.0}))
        assert r["required_fallbacks"] == 0 and r["strict_violated"] == 0
        assert r["max_vol_wait"] <= 60.0 + 1e-6
        assert r["placed_pct"] == 100.0
