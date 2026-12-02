"""Plan 11 P3: the gymnasium environment (rl_env.py) and the features (rl_features.py). Skipped without the RL extra."""
import random

import pytest

gym = pytest.importorskip("gymnasium")
np = pytest.importorskip("numpy")

import rl_env                                                          # noqa: E402
import simulate                                                        # noqa: E402
from rl_features import FEATURES, observe                              # noqa: E402
from scoring.inventory import PERF_MODEL_COST, cost_overrides          # noqa: E402
from strictness import POLICIES, Cfg                                   # noqa: E402
from strictness import rl                                              # noqa: E402


def play(env, agent, seed=None):
    """One episode; agent(obs, t) -> action. -> (observations, rewards, final info)."""
    obs, info = env.reset(seed=seed)
    obss, rews, t = [obs], [], 0
    while True:
        obs, r, done, trunc, info = env.step(agent(obs, t))
        rews.append(r)
        t += 1
        if done or trunc:
            return obss, rews, info
        obss.append(obs)


def test_check_env():
    from gymnasium.utils.env_checker import check_env
    # the checker resets with its own seeds (123, ...); it trains nothing, so opt in to low seeds explicitly
    check_env(rl_env.StrictnessEnv(allow_eval_seeds=True), skip_render_check=True)


@pytest.mark.parametrize("use_ewait", [True, False])
def test_return_is_minus_sum_jct(use_ewait):
    env = rl_env.StrictnessEnv(use_ewait=use_ewait)
    for k in range(4):
        _, rews, info = play(env, lambda o, t: t % 2, seed=1000 + k)
        assert sum(rews) == pytest.approx(-info["sum_jct"] / rl_env.REWARD_SCALE, rel=1e-9)
        assert info["sum_jct"] == pytest.approx(info["mean_jct"] * 60, rel=1e-9)
        assert info["placed_pct"] == 100.0 and info["decisions"] == len(rews)


def test_always_fall_back_matches_arm_a():
    """The environment drives the same simulator: an always-FALL_BACK agent reproduces policy A's episode."""
    env = rl_env.StrictnessEnv()
    for k in range(4):
        s = 1000 + k
        _, _, info = play(env, lambda o, t: rl.FALL_BACK, seed=s)
        with cost_overrides(PERF_MODEL_COST):
            inv0 = simulate._inv0()
            tasks = simulate.enrich(simulate.workload(60, simulate.LOADS[env.load_of(s)], random.Random(s), inv0),
                                    s, inv0, True)
            a = simulate.run_policy(POLICIES["immediate"].decide, tasks, inv0, s, Cfg())
        assert (info["mean_jct"], info["p95_jct"], info["fallbacks"]) == (a["mean_jct"], a["p95_jct"], a["fallbacks"])


def test_deterministic():
    agent = lambda o, t: int(o[4] < 0.2)                    # wait while waited < 0.2 W_max
    a = play(rl_env.StrictnessEnv(), agent, seed=1007)
    b = play(rl_env.StrictnessEnv(), agent, seed=1007)
    assert all(np.array_equal(x, y) for x, y in zip(a[0], b[0])) and len(a[0]) == len(b[0])
    assert a[1] == b[1] and a[2] == b[2]


def test_evaluation_seeds_refused():
    with pytest.raises(ValueError):
        rl_env.StrictnessEnv(seed_start=0)
    env = rl_env.StrictnessEnv()
    for s in (0, 49, 999):
        with pytest.raises(ValueError):
            env.reset(seed=s)
    env.reset(seed=1000)                                    # the first training seed is fine
    rl_env.StrictnessEnv(seed_start=0, allow_eval_seeds=True).reset(seed=3)   # explicit opt-in (evaluation tools)


def test_episodes_without_a_dilemma_are_skipped():
    env = rl_env.StrictnessEnv(tasks=4, loads=("medium",))
    for k in range(30):
        _, _, info = play(env, lambda o, t: rl.FALL_BACK)
        assert info["decisions"] >= 1                       # every episode that is played has a decision
    assert env.skipped > 0


def test_observation_matches_observe_and_space():
    """The env's observation is observe() on the decide() arguments (what policy D sees at evaluation)."""
    env = rl_env.StrictnessEnv()
    obs, _ = env.reset(seed=1003)
    for t in range(10):
        c = env.ctx
        with cost_overrides(PERF_MODEL_COST):
            want = observe(c["job"], c["now"], c["inv"], c["running"], c["cfg"], c["ahead"])
        assert np.array_equal(obs, np.asarray(want, dtype=np.float32)) and env.observation_space.contains(obs)
        assert rl.is_dilemma(c["job"], c["now"], c["cfg"], rl.feasible_tiers(c["inv"], c["job"]))
        obs, _, done, _, _ = env.step(rl.WAIT)
        if done:
            break


def test_no_ewait_zeroes_only_those_features():
    a, _ = rl_env.StrictnessEnv(use_ewait=True).reset(seed=1001)
    b, _ = rl_env.StrictnessEnv(use_ewait=False).reset(seed=1001)
    i, j = FEATURES.index("ewait0"), FEATURES.index("ewait0_ok")
    assert b[i] == 0 and b[j] == 0 and len(a) == len(b) == len(FEATURES)
    assert np.array_equal(np.delete(a, [i, j]), np.delete(b, [i, j]))
