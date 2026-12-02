#!/usr/bin/env python3
"""Train the RL strictness policy D (plan 11 P4). Needs the optional RL extra (requirements-rl.txt).

  .venv/bin/python train_rl.py --steps 20000 --out models/smoke          # smoke run: throughput + first signal
  .venv/bin/python train_rl.py --steps 1000000 --out models/rl_strictness_v1
  .venv/bin/python train_rl.py --steps ... --no-ewait --out models/...    # P6 ablation: without C's E[wait] feature

MaskablePPO (sb3-contrib), MLP 2x64, gamma 1.0 (plan 11 D6 said 0.999; v1 showed that a per-decision discount makes
WAIT look cheap, see --gamma), otherwise default PPO hyperparameters, on --envs
parallel StrictnessEnv games (rl_env.py). Env i plays training seeds seed + i, seed + i + envs, ... (all >= 1000).

Progress check every --check-every steps: the DETERMINISTIC policy plays CHECK_SEEDS (fixed training-range seeds
that training never reaches) through the evaluation path itself (strictness.rl.make_decide + rl_features.observe +
simulate.run_policy), and its mean JCT is compared with policies A and C on the same seeds. Evaluation seeds 0-49
are never touched here.

Output in --out: model.zip, config.json (hyperparameters, features, package versions, timing), train_log.csv,
learning_curve.png.
"""
import argparse
import csv
import datetime
import json
import os
import random
import statistics
import time

import numpy as np

import simulate
from rl_features import FEATURES, observe
from scoring.inventory import PERF_MODEL_COST, cost_overrides
from strictness import POLICIES, Cfg
from strictness import rl

HERE = os.path.dirname(os.path.abspath(__file__))
CHECK_SEEDS = list(range(500000, 500020))       # training-range seeds (>= 1000) that training never reaches


def check_episode(seed, loads=("medium", "high"), tasks=60):
    """(load, tasks, inv0) of a check seed; the load is drawn exactly like rl_env.StrictnessEnv.load_of()."""
    import rl_env
    load = loads[random.Random(f"load-{seed}").randrange(len(loads))]
    inv0 = simulate._inv0()
    t = simulate.enrich(simulate.workload(tasks, simulate.LOADS[load], random.Random(seed), inv0), seed, inv0, True)
    assert seed >= rl_env.TRAIN_SEED_MIN
    return load, t, inv0


def model_choose(model, use_ewait):
    """choose() for strictness.rl.make_decide: the model's deterministic action on observe()."""
    def choose(job, now, inv, running, cfg, ahead):
        obs = np.asarray(observe(job, now, inv, running, cfg, ahead, use_ewait), dtype=np.float32)
        a, _ = model.predict(obs, deterministic=True, action_masks=np.array([True, True]))
        return int(a)
    return choose


def run_arm(decide, seeds, wmax=120.0):
    with cost_overrides(PERF_MODEL_COST):
        out = []
        for s in seeds:
            load, tasks, inv0 = check_episode(s)
            out.append(simulate.run_policy(decide, tasks, inv0, s, Cfg(wmax=wmax)))
        return out


def summary(runs):
    return {"mean_jct": statistics.mean(r["mean_jct"] for r in runs),
            "p95_jct": statistics.mean(r["p95_jct"] for r in runs),
            "tier1_pct": statistics.mean(r["tier1_pct"] for r in runs),
            "fallbacks": statistics.mean(r["fallbacks"] for r in runs)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--steps", type=int, required=True)
    ap.add_argument("--envs", type=int, default=7)
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--out", required=True)
    ap.add_argument("--no-ewait", action="store_true", help="P6 ablation: zero C's E[wait] features")
    ap.add_argument("--check-every", type=int, default=50000)
    ap.add_argument("--gamma", type=float, default=1.0,
                    help="discount per DECISION. 1.0 (default): episodes are finite, and any gamma < 1 makes WAIT look "
                         "cheap, because each WAIT adds a decision (v1 used 0.999 and collapsed to always-WAIT)")
    a = ap.parse_args(argv)
    import torch
    from sb3_contrib import MaskablePPO
    from stable_baselines3.common.callbacks import BaseCallback
    from stable_baselines3.common.vec_env import SubprocVecEnv, VecMonitor

    import rl_env
    if a.seed < rl_env.TRAIN_SEED_MIN:
        raise SystemExit(f"--seed must be >= {rl_env.TRAIN_SEED_MIN} (evaluation seeds are never used for training)")
    torch.set_num_threads(1)
    use_ewait = not a.no_ewait
    os.makedirs(a.out, exist_ok=True)

    print("baselines A and C on the check seeds ...", flush=True)
    t0 = time.time()
    base = {"A": summary(run_arm(POLICIES["immediate"].decide, CHECK_SEEDS)),
            "C": summary(run_arm(POLICIES["completion_q"].decide, CHECK_SEEDS))}
    print(f"  A {base['A']['mean_jct']:.2f}, C {base['C']['mean_jct']:.2f} ({time.time() - t0:.0f} s)", flush=True)

    make = lambda i: (lambda: rl_env.StrictnessEnv(seed_start=a.seed + i, seed_step=a.envs, use_ewait=use_ewait))
    venv = VecMonitor(SubprocVecEnv([make(i) for i in range(a.envs)], start_method="fork"))
    model = MaskablePPO("MlpPolicy", venv, gamma=a.gamma, policy_kwargs={"net_arch": [64, 64]}, seed=a.seed,
                        device="cpu", verbose=0)
    log_path = os.path.join(a.out, "train_log.csv")
    log_f = open(log_path, "w", newline="")
    log = csv.writer(log_f)
    log.writerow(["steps", "seconds", "steps_per_s", "ep_return_mean", "ep_len_mean", "check_mean_jct",
                  "check_p95_jct", "check_fallbacks", "A_mean_jct", "C_mean_jct", "gap_closed_vs_A_to_C"])
    t_train = time.time()

    def check(steps):
        t1 = time.time()
        rl_runs = run_arm(rl.make_decide(model_choose(model, use_ewait)), CHECK_SEEDS)
        s = summary(rl_runs)
        buf = list(model.ep_info_buffer) if model.ep_info_buffer else []
        ret = statistics.mean(e["r"] for e in buf) if buf else float("nan")
        ln = statistics.mean(e["l"] for e in buf) if buf else float("nan")
        el = time.time() - t_train
        gap = (base["A"]["mean_jct"] - s["mean_jct"]) / (base["A"]["mean_jct"] - base["C"]["mean_jct"]) \
            if base["A"]["mean_jct"] != base["C"]["mean_jct"] else float("nan")
        row = [steps, round(el, 1), round(steps / el, 1) if el > 0 and steps else 0, ret, ln, s["mean_jct"],
               s["p95_jct"], s["fallbacks"], base["A"]["mean_jct"], base["C"]["mean_jct"], gap]
        log.writerow(row)
        log_f.flush()
        print(f"  steps {steps:>8}  {row[2]:>7} steps/s  return {ret:7.3f}  check JCT {s['mean_jct']:.2f} "
              f"(A {base['A']['mean_jct']:.2f}, C {base['C']['mean_jct']:.2f})  fallbacks {s['fallbacks']:.2f}  "
              f"[check {time.time() - t1:.0f} s]", flush=True)
        return s

    class Every(BaseCallback):
        def __init__(self):
            super().__init__()
            self.next = a.check_every

        def _on_step(self):
            if self.num_timesteps >= self.next:
                self.next += a.check_every
                check(self.num_timesteps)
            return True

    check(0)
    model.learn(total_timesteps=a.steps, callback=Every())
    train_secs = time.time() - t_train
    final = check(model.num_timesteps)
    model.save(os.path.join(a.out, "model.zip"))
    venv.close()
    log_f.close()

    import gymnasium
    import sb3_contrib
    import stable_baselines3
    cfg = {"created": f"{datetime.datetime.now():%Y-%m-%d %H:%M}", "args": vars(a), "use_ewait": use_ewait,
           "algorithm": "MaskablePPO", "gamma": a.gamma, "net_arch": [64, 64], "ppo_defaults": {
               k: getattr(model, k) for k in ("n_steps", "batch_size", "n_epochs", "learning_rate", "gae_lambda",
                                              "ent_coef", "vf_coef", "max_grad_norm")},
           "clip_range": 0.2, "features": FEATURES, "reward_scale": rl_env.REWARD_SCALE, "delta": rl.DELTA,
           "check_seeds": [CHECK_SEEDS[0], CHECK_SEEDS[-1]], "timesteps": model.num_timesteps,
           "train_seconds": round(train_secs, 1), "baselines_on_check_seeds": base, "final_check": final,
           "versions": {"torch": torch.__version__, "gymnasium": gymnasium.__version__,
                        "stable_baselines3": stable_baselines3.__version__, "sb3_contrib": sb3_contrib.__version__,
                        "numpy": np.__version__}}
    json.dump(cfg, open(os.path.join(a.out, "config.json"), "w"), indent=1, default=str)
    plot(log_path, os.path.join(a.out, "learning_curve.png"))
    print(f"saved {a.out}/model.zip, config.json, train_log.csv, learning_curve.png ({train_secs:.0f} s training)")


def plot(log_path, png):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    rows = list(csv.DictReader(open(log_path)))
    x = [int(r["steps"]) for r in rows]
    fig, ax = plt.subplots(figsize=(7, 4))
    ax.plot(x, [float(r["check_mean_jct"]) for r in rows], marker="o", label="policy D (RL), deterministic")
    ax.axhline(float(rows[0]["A_mean_jct"]), color="grey", linestyle="--", label="A (immediate)")
    ax.axhline(float(rows[0]["C_mean_jct"]), color="black", linestyle=":", label="C (completion_q)")
    ax.set_xlabel("training steps (decisions)")
    ax.set_ylabel(f"mean JCT on {len(CHECK_SEEDS)} check seeds")
    ax.legend()
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(png, dpi=120)


if __name__ == "__main__":
    import sys
    main(sys.argv[1:])
