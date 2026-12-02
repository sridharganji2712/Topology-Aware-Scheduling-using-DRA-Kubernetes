"""RL option 1: override policy C (strictness/rl.py make_override_decide / override_train_decide, rl_features
observe_override, train_rl_override.py's numpy policy)."""
import random

import numpy as np
import pytest

import simulate
from rl_features import FEATURES_OVERRIDE, observe_override
from scoring.inventory import PERF_MODEL_COST, cost_overrides
from strictness import POLICIES, Cfg
from strictness import rl

C = POLICIES["completion_q"].decide


def episodes(seeds=range(1000, 1004)):
    inv0 = simulate._inv0()
    for load, inter in simulate.LOADS.items():
        for s in seeds:
            yield load, s, inv0, simulate.enrich(simulate.workload(60, inter, random.Random(s), inv0), s, inv0, True)


def drive(decide, tasks, inv0, seed, agent):
    gen = simulate.run_policy_steps(decide, tasks, inv0, seed, Cfg())
    n = 0
    try:
        ctx = next(gen)
        while True:
            n += 1
            ctx = gen.send(agent(ctx))
    except StopIteration as stop:
        return stop.value[0], n


@pytest.fixture(scope="module")
def perf():
    with cost_overrides(PERF_MODEL_COST):
        yield


def test_always_follow_is_policy_c(perf):
    asked = 0
    for load, s, inv0, tasks in episodes():
        c = simulate.run_policy(C, tasks, inv0, s, Cfg())
        train, n = drive(rl.override_train_decide(C), tasks, inv0, s, lambda ctx: rl.FOLLOW)
        ev = simulate.run_policy(rl.make_override_decide(C, lambda *a: rl.FOLLOW), tasks, inv0, s, Cfg())
        asked += n
        assert train == c and ev == c, (load, s)
    assert asked > 0


def agent_rule(base_wait, now, wmax=120.0):
    """A deterministic test agent: fall back when C plans to wait more than 0.2 W_max."""
    return rl.FALL_BACK if (base_wait.until is None or base_wait.until - now > 0.2 * wmax) else rl.FOLLOW


def test_training_equals_evaluation(perf):
    changed = 0
    for load, s, inv0, tasks in episodes():
        train, _ = drive(rl.override_train_decide(C), tasks, inv0, s,
                         lambda ctx: agent_rule(ctx["ask"].wait, ctx["now"]))
        ev = simulate.run_policy(rl.make_override_decide(C, lambda job, now, inv, running, cfg, ahead, w:
                                                         agent_rule(w, now)), tasks, inv0, s, Cfg())
        assert train == ev, (load, s)
        changed += train != simulate.run_policy(C, tasks, inv0, s, Cfg())
    assert changed > 0


def test_asked_only_at_override_points(perf):
    ok = []

    def agent(ctx):
        j, inv, cfg = ctx["job"], ctx["inv"], ctx["cfg"]
        ok.append(type(ctx["ask"].wait).__name__ == "Wait" and len(j["tiers"]) == 2
                  and 1 in rl.feasible_tiers(inv, j) and ctx["now"] - j["arrived"] < cfg.wmax
                  and len(observe_override(j, ctx["now"], inv, ctx["running"], cfg, ctx["ahead"], ctx["ask"].wait))
                  == len(FEATURES_OVERRIDE))
        return rl.FALL_BACK
    for load, s, inv0, tasks in episodes():
        r, _ = drive(rl.override_train_decide(C), tasks, inv0, s, agent)
        assert r["placed_pct"] == 100.0 and r["required_fallbacks"] == 0 and r["max_vol_wait"] <= 120 + 1e-6
    assert ok and all(ok)


def test_initial_policy_is_c_and_numpy_matches_torch(perf):
    torch = pytest.importorskip("torch")
    import train_rl_override as t
    torch.manual_seed(0)
    net = torch.nn.Sequential(torch.nn.Linear(len(FEATURES_OVERRIDE), 64), torch.nn.Tanh(), torch.nn.Linear(64, 64),
                              torch.nn.Tanh(), torch.nn.Linear(64, 1))
    with torch.no_grad():
        net[4].weight.mul_(0.01)
        net[4].bias.fill_(-3.0)
    params = [p.detach().numpy().astype(np.float64) for p in net.parameters()]
    x = np.random.default_rng(0).uniform(-1, 4, size=(50, len(FEATURES_OVERRIDE)))
    want = torch.sigmoid(net(torch.tensor(x, dtype=torch.float32))).detach().numpy().ravel()
    got = np.array([t.p_fall_back(params, xi) for xi in x])
    assert np.allclose(got, want, atol=1e-5)
    assert got.max() < 0.1                                   # starts close to "always follow"
    for load, s, inv0, tasks in episodes(range(1000, 1002)):  # deterministic initial policy == C
        d = simulate.run_policy(rl.make_override_decide(C, t.choose_fn(params)), tasks, inv0, s, Cfg())
        assert d == simulate.run_policy(C, tasks, inv0, s, Cfg())
