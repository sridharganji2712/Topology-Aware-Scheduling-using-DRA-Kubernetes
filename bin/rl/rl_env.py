"""Gymnasium environment for the RL strictness policy D (plan 11 P3). Needs the optional RL extra (requirements-rl.txt).

One episode = one simulated stretch of cluster time: 60 jobs (E1 workload), load medium or high drawn 50/50 per
episode (plan 11 D7), perf model on. One step = one DILEMMA decision (strictness/rl.py): the agent picks
  0 FALL_BACK  place the job on tier 1 (node) now
  1 WAIT       re-decide after rl.DELTA time units, or at the next arrival/completion
Every other decision is fixed (rl.train_decide). Observation: rl_features.observe() (16 values, see there).

Reward (plan 11 D4, Decima-style): between consecutive decisions, minus the growth of
  area = integral over time of the number of jobs in the system (arrived, not finished)
divided by REWARD_SCALE. Summed over an episode it is exactly -sum(JCT) / REWARD_SCALE, so maximising the return
minimises mean JCT, and a wait is charged for every job it keeps in the system, not just the waiting one.

Seeds: episodes use seeds seed_start, seed_start + seed_step, ... Evaluation seeds 0-49 (and anything below
TRAIN_SEED_MIN = 1000) are refused unless allow_eval_seeds=True (plan 11 rule: never train or tune on them).
An episode in which no dilemma ever happens has nothing to learn from; reset() skips it (counted in .skipped).
"""
import random

import gymnasium as gym
import numpy as np
from gymnasium import spaces

import simulate
from rl_features import FEATURES, HIGH, LOW, observe
from scoring.inventory import PERF_MODEL_COST, cost_overrides
from strictness import Cfg
from strictness import rl

TRAIN_SEED_MIN = 1000
REWARD_SCALE = 1000.0           # an episode's sum of JCT is ~4,500-6,500 time units -> return ~ -4.5 to -6.5
MAX_SKIP = 1000


class StrictnessEnv(gym.Env):
    metadata = {"render_modes": []}

    def __init__(self, seed_start=TRAIN_SEED_MIN, seed_step=1, loads=("medium", "high"), tasks=60, wmax=120.0,
                 use_ewait=True, sigma=0.0, c_scale=1.0, allow_eval_seeds=False):
        self.allow_eval_seeds = allow_eval_seeds
        self._check_seed(seed_start)
        self.seed_step, self.loads, self.tasks = seed_step, tuple(loads), tasks
        self.cfg, self.use_ewait, self.sigma, self.c_scale = Cfg(wmax=wmax), use_ewait, sigma, c_scale
        self.action_space = spaces.Discrete(2)
        self.observation_space = spaces.Box(LOW, HIGH, (len(FEATURES),), np.float32)
        self._next_seed, self.skipped, self.gen, self.ctx = seed_start, 0, None, None

    # ------------------------------------------------------------------------------------------------ helpers
    def _check_seed(self, seed):
        if seed < TRAIN_SEED_MIN and not self.allow_eval_seeds:
            raise ValueError(f"seed {seed} < {TRAIN_SEED_MIN}: evaluation seeds are never used for training")

    def _obs(self, ctx):
        return np.asarray(observe(ctx["job"], ctx["now"], ctx["inv"], ctx["running"], ctx["cfg"], ctx["ahead"],
                                  self.use_ewait), dtype=np.float32)

    def load_of(self, seed):
        return self.loads[random.Random(f"load-{seed}").randrange(len(self.loads))]

    def _start(self, seed):
        """Start the episode of `seed`; -> the first pause context, or None if it has no dilemma at all."""
        self.seed, self.load = seed, self.load_of(seed)
        inv0 = simulate._inv0()
        tasks = simulate.enrich(simulate.workload(self.tasks, simulate.LOADS[self.load], random.Random(seed), inv0),
                                seed, inv0, True, self.sigma, 1.0, self.c_scale)
        self.gen = simulate.run_policy_steps(rl.train_decide, tasks, inv0, seed, self.cfg)
        self.area_prev, self.decisions = 0.0, 0
        try:
            return next(self.gen)
        except StopIteration:
            self.gen = None
            return None

    # ------------------------------------------------------------------------------------------------ gym API
    def reset(self, seed=None, options=None):
        super().reset(seed=seed)
        if seed is not None:
            self._check_seed(seed)
            self._next_seed = seed
        with cost_overrides(PERF_MODEL_COST):
            for _ in range(MAX_SKIP):
                s = self._next_seed
                self._check_seed(s)
                self._next_seed += self.seed_step
                ctx = self._start(s)
                if ctx is not None:
                    self.ctx = ctx
                    return self._obs(ctx), {"episode_seed": s, "load": self.load}
                self.skipped += 1
        raise RuntimeError(f"no dilemma in {MAX_SKIP} consecutive episodes")

    def step(self, action):
        if self.gen is None:
            raise RuntimeError("step() before reset() or after the episode ended")
        self.decisions += 1
        info = {"episode_seed": self.seed, "load": self.load}
        with cost_overrides(PERF_MODEL_COST):
            try:
                self.ctx = self.gen.send(int(action))
                area, done = self.ctx["area"], False
                obs = self._obs(self.ctx)
            except StopIteration as stop:
                result, area = stop.value
                done, self.gen = True, None
                obs = np.zeros(len(FEATURES), dtype=np.float32)
                info.update({"sum_jct": area, "decisions": self.decisions,
                             **{k: result[k] for k in ("mean_jct", "p95_jct", "tier1_pct", "fallbacks", "placed_pct")}})
        reward = -(area - self.area_prev) / REWARD_SCALE
        self.area_prev = area
        return obs, reward, done, False, info

    def action_masks(self):
        """For sb3_contrib.MaskablePPO. Both actions are always valid in the dilemma (plan 11 D1/D2)."""
        return np.array([True, True])
