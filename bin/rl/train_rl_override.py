#!/usr/bin/env python3
"""RL option 1 (2026-11-29): learn when to OVERRIDE policy C with an earlier fall-back. Needs torch (requirements-rl.txt).

  .venv/bin/python train_rl_override.py --iters 150 --out models/rl_override_v1

Why this design (after v1/v2 failed, docs/10-progress-log.md §6.6):
  - Action only where C would WAIT although the job could fall back now: FOLLOW (C's wait) or FALL_BACK. An agent that
    always follows IS policy C, so training starts from C (the policy is initialised to P(FALL_BACK) ~ 5%).
  - Same-seed group baseline (input-dependent baseline, Mao et al., ICLR 2019): every training seed is played G times
    with the stochastic policy; an episode's advantage = its return - the mean return of the G episodes of the SAME
    seed. The job stream is identical inside a group, so the luck of the arrivals cancels; what is left is the effect
    of the agent's own choices. REINFORCE with that advantage on every decision of the episode, gamma = 1
    (return = -sum(JCT) / 1000).
  - Workers run whole episodes with a numpy copy of the policy (no torch in the workers); the main process does the
    gradient step in torch.

Seeds: training 1000, 1001, ... (B new seeds per iteration); monitoring CHECK_SEEDS 500000-500019; final verdict on
VALID_SEEDS 500100-500199 (never used for training or monitoring). Evaluation seeds 0-49 are never touched.
Verdict rule (fixed before training): D replaces C only if its mean JCT on VALID_SEEDS is better than C's with the
paired 95% CI excluding 0.
Output in --out: policy.pt, config.json, train_log.csv, validation.json, learning_curve.png.
"""
import argparse
import csv
import datetime
import json
import multiprocessing
import os
import random
import statistics
import time

import numpy as np

import simulate
from rl_features import FEATURES_OVERRIDE, observe_override
from scoring.inventory import PERF_MODEL_COST, cost_overrides
from strictness import POLICIES, Cfg
from strictness import rl

HERE = os.path.dirname(os.path.abspath(__file__))
TRAIN_SEED_MIN = 1000
CHECK_SEEDS = list(range(500000, 500020))
VALID_SEEDS = list(range(500100, 500200))
BASE = "completion_q"                              # policy C
LOADS = ("medium", "high")


def load_of(seed):
    """Same 50/50 draw as rl_env.StrictnessEnv.load_of()."""
    return LOADS[random.Random(f"load-{seed}").randrange(len(LOADS))]


def episode_tasks(seed):
    inv0 = simulate._inv0()
    return simulate.enrich(simulate.workload(60, simulate.LOADS[load_of(seed)], random.Random(seed), inv0), seed,
                           inv0, True), inv0


# ------------------------------------------------------------------------------------------------ numpy policy
def p_fall_back(params, x):
    """P(FALL_BACK | x) for the MLP 17 -> 64 -> 64 -> 1 (tanh), params = [W1, b1, W2, b2, W3, b3] as numpy arrays."""
    w1, b1, w2, b2, w3, b3 = params
    h = np.tanh(x @ w1.T + b1)
    h = np.tanh(h @ w2.T + b2)
    z = float((h @ w3.T + b3).item())
    return 1.0 / (1.0 + np.exp(-z))


def choose_fn(params):
    """Deterministic choose() for strictness.rl.make_override_decide (evaluation path)."""
    def choose(job, now, inv, running, cfg, ahead, base_wait):
        x = np.asarray(observe_override(job, now, inv, running, cfg, ahead, base_wait), dtype=np.float64)
        return rl.FALL_BACK if p_fall_back(params, x) > 0.5 else rl.FOLLOW
    return choose


def play(args):
    """One training episode with the stochastic policy. -> (seed, observations, actions, return, metrics)."""
    params, seed, rollout, it = args
    assert seed >= TRAIN_SEED_MIN
    rng = np.random.default_rng([it, seed, rollout])
    obs, acts = [], []
    with cost_overrides(PERF_MODEL_COST):
        tasks, inv0 = episode_tasks(seed)
        gen = simulate.run_policy_steps(rl.override_train_decide(POLICIES[BASE].decide), tasks, inv0, seed, Cfg())
        try:
            ctx = next(gen)
            while True:
                x = np.asarray(observe_override(ctx["job"], ctx["now"], ctx["inv"], ctx["running"], ctx["cfg"],
                                                ctx["ahead"], ctx["ask"].wait), dtype=np.float64)
                a = rl.FALL_BACK if rng.random() < p_fall_back(params, x) else rl.FOLLOW
                obs.append(x)
                acts.append(a)
                ctx = gen.send(a)
        except StopIteration as stop:
            result, area = stop.value
    return seed, obs, acts, -area / 1000.0, {k: result[k] for k in ("mean_jct", "p95_jct", "fallbacks")}


def evaluate(args):
    """Deterministic evaluation through the EVALUATION path (make_override_decide + run_policy)."""
    params, seed, arm = args
    with cost_overrides(PERF_MODEL_COST):
        tasks, inv0 = episode_tasks(seed)
        if arm == "D":
            decide = rl.make_override_decide(POLICIES[BASE].decide, choose_fn(params))
        else:
            decide = POLICIES[{"A": "immediate", "C": "completion_q"}[arm]].decide
        r = simulate.run_policy(decide, tasks, inv0, seed, Cfg())
    return arm, seed, {k: r[k] for k in ("mean_jct", "p95_jct", "tier1_pct", "fallbacks", "util_pct",
                                         "stranded_gpus")}


def run_eval(pool, params, seeds, arms):
    res = pool.map(evaluate, [(params, s, a) for a in arms for s in seeds], chunksize=2)
    out = {a: [None] * len(seeds) for a in arms}
    idx = {s: i for i, s in enumerate(seeds)}
    for a, s, r in res:
        out[a][idx[s]] = r
    return out


def ci(d):
    return statistics.mean(d), 1.96 * statistics.stdev(d) / len(d) ** 0.5


# ------------------------------------------------------------------------------------------------ training
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--iters", type=int, default=150)
    ap.add_argument("--seeds-per-iter", type=int, default=16, help="B: distinct training seeds per iteration")
    ap.add_argument("--group", type=int, default=8, help="G: stochastic rollouts per seed (same job stream)")
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--init-bias", type=float, default=-3.0, help="initial logit of FALL_BACK (-3 -> P ~ 0.047)")
    ap.add_argument("--check-every", type=int, default=10)
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--procs", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.seed < TRAIN_SEED_MIN:
        raise SystemExit(f"--seed must be >= {TRAIN_SEED_MIN}")
    import torch
    torch.manual_seed(a.seed)
    torch.set_num_threads(1)
    os.makedirs(a.out, exist_ok=True)
    nin = len(FEATURES_OVERRIDE)
    net = torch.nn.Sequential(torch.nn.Linear(nin, 64), torch.nn.Tanh(), torch.nn.Linear(64, 64), torch.nn.Tanh(),
                              torch.nn.Linear(64, 1))
    with torch.no_grad():
        net[4].weight.mul_(0.01)
        net[4].bias.fill_(a.init_bias)
    opt = torch.optim.Adam(net.parameters(), lr=a.lr)
    params = lambda: [p.detach().numpy().astype(np.float64).copy() for p in net.parameters()]

    pool = multiprocessing.get_context("fork").Pool(a.procs)
    t0 = time.time()
    base_check = run_eval(pool, None, CHECK_SEEDS, ["A", "C"])
    mj = lambda rs: statistics.mean(r["mean_jct"] for r in rs)
    print(f"check seeds: A {mj(base_check['A']):.2f}, C {mj(base_check['C']):.2f} ({time.time() - t0:.0f} s)",
          flush=True)
    log_f = open(os.path.join(a.out, "train_log.csv"), "w", newline="")
    log = csv.writer(log_f)
    log.writerow(["iter", "seconds", "episodes", "decisions", "fallback_rate", "mean_return", "adv_std",
                  "check_mean_jct", "check_fallbacks", "A_mean_jct", "C_mean_jct"])
    next_seed, t_train = a.seed, time.time()

    def check(it, row_extra):
        ev = run_eval(pool, params(), CHECK_SEEDS, ["D"])["D"]
        row = row_extra + [mj(ev), statistics.mean(r["fallbacks"] for r in ev), mj(base_check["A"]),
                           mj(base_check["C"])]
        log.writerow(row)
        log_f.flush()
        print(f"  iter {it:>4}  {row[1]:>6.0f} s  fallback rate {row[4]:.3f}  return {row[5]:+.4f}  "
              f"check JCT {row[7]:.2f} (A {row[9]:.2f}, C {row[10]:.2f})", flush=True)

    check(0, [0, 0, 0, 0, float("nan"), float("nan"), float("nan")])
    for it in range(1, a.iters + 1):
        seeds = list(range(next_seed, next_seed + a.seeds_per_iter))
        next_seed += a.seeds_per_iter
        p = params()
        eps = pool.map(play, [(p, s, g, it) for s in seeds for g in range(a.group)], chunksize=1)
        by_seed = {}
        for e in eps:
            by_seed.setdefault(e[0], []).append(e[3])
        adv = np.array([e[3] - statistics.mean(by_seed[e[0]]) for e in eps])
        adv_std = float(adv.std())
        adv = adv / (adv_std + 1e-8)
        xs, acts, ws = [], [], []
        for (seed, obs, act, ret, _), A_e in zip(eps, adv):
            xs += obs
            acts += act
            ws += [A_e] * len(obs)
        n_dec = len(xs)
        if n_dec:
            x = torch.tensor(np.array(xs), dtype=torch.float32)
            y = torch.tensor([1.0 if act == rl.FALL_BACK else 0.0 for act in acts])
            w = torch.tensor(ws, dtype=torch.float32)
            logits = net(x).squeeze(-1)
            logp = -torch.nn.functional.binary_cross_entropy_with_logits(logits, y, reduction="none")
            loss = -(w * logp).sum() / len(eps)
            opt.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(net.parameters(), 1.0)
            opt.step()
        fb_rate = sum(1 for act in acts if act == rl.FALL_BACK) / max(1, n_dec)
        mean_ret = statistics.mean(e[3] for e in eps)
        extra = [it, round(time.time() - t_train, 1), len(eps), n_dec, fb_rate, mean_ret, adv_std]
        if it % a.check_every == 0 or it == a.iters:
            check(it, extra)
        else:
            log.writerow(extra + ["", "", "", ""])
            log_f.flush()
    train_secs = time.time() - t_train
    torch.save(net.state_dict(), os.path.join(a.out, "policy.pt"))
    np.savez(os.path.join(a.out, "policy_numpy.npz"), *params())

    # ------------------------------------------------------------------ verdict on the validation seeds
    print("validation on 100 fresh seeds ...", flush=True)
    val = run_eval(pool, params(), VALID_SEEDS, ["A", "C", "D"])
    pool.close()
    verdict = {}
    for m in ("mean_jct", "p95_jct", "tier1_pct", "fallbacks", "util_pct", "stranded_gpus"):
        verdict[m] = {arm: statistics.mean(r[m] for r in val[arm]) for arm in ("A", "C", "D")}
        verdict[m]["D-C"] = ci([d[m] - c[m] for d, c in zip(val["D"], val["C"])])
        verdict[m]["D-A"] = ci([d[m] - x[m] for d, x in zip(val["D"], val["A"])])
    mu, h = verdict["mean_jct"]["D-C"]
    passed = mu < 0 and abs(mu) > h
    for ld in LOADS:
        idx = [i for i, s in enumerate(VALID_SEEDS) if load_of(s) == ld]
        verdict[f"mean_jct_{ld}"] = {
            "n": len(idx), "D-C": ci([val["D"][i]["mean_jct"] - val["C"][i]["mean_jct"] for i in idx]),
            "D-A": ci([val["D"][i]["mean_jct"] - val["A"][i]["mean_jct"] for i in idx])}
    json.dump({"valid_seeds": [VALID_SEEDS[0], VALID_SEEDS[-1]], "verdict": verdict, "passed": passed,
               "rule": "D replaces C only if mean JCT on the validation seeds is better than C with the paired 95% "
                       "CI excluding 0"}, open(os.path.join(a.out, "validation.json"), "w"), indent=1)
    json.dump({"created": f"{datetime.datetime.now():%Y-%m-%d %H:%M}", "args": vars(a), "features": FEATURES_OVERRIDE,
               "base_policy": BASE, "train_seconds": round(train_secs, 1), "training_seeds": [a.seed, next_seed - 1],
               "check_seeds": [CHECK_SEEDS[0], CHECK_SEEDS[-1]], "torch": torch.__version__},
              open(os.path.join(a.out, "config.json"), "w"), indent=1)
    log_f.close()
    plot(os.path.join(a.out, "train_log.csv"), os.path.join(a.out, "learning_curve.png"))
    print(f"\nVALIDATION (100 seeds, paired): mean JCT A {verdict['mean_jct']['A']:.2f}, C {verdict['mean_jct']['C']:.2f}, "
          f"D {verdict['mean_jct']['D']:.2f}; D - C = {mu:+.2f} ± {h:.2f}; "
          f"p95 D - C = {verdict['p95_jct']['D-C'][0]:+.2f} ± {verdict['p95_jct']['D-C'][1]:.2f}")
    for ld in LOADS:
        v = verdict[f"mean_jct_{ld}"]
        print(f"  {ld} ({v['n']} seeds): D - C = {v['D-C'][0]:+.2f} ± {v['D-C'][1]:.2f}, "
              f"D - A = {v['D-A'][0]:+.2f} ± {v['D-A'][1]:.2f}")
    print("VERDICT:", "PASS: D beats C" if passed else "FAIL: no reliable gain over C -> option 3")
    print(f"saved {a.out}/ ({train_secs:.0f} s training)")


def plot(log_path, png):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    rows = [r for r in csv.DictReader(open(log_path)) if r["check_mean_jct"]]
    x = [int(r["iter"]) for r in rows]
    fig, ax = plt.subplots(figsize=(7, 4))
    ax.plot(x, [float(r["check_mean_jct"]) for r in rows], marker="o", label="D (override C), deterministic")
    ax.axhline(float(rows[0]["A_mean_jct"]), color="grey", linestyle="--", label="A (immediate)")
    ax.axhline(float(rows[0]["C_mean_jct"]), color="black", linestyle=":", label="C (completion_q)")
    ax.set_xlabel("iteration")
    ax.set_ylabel(f"mean JCT on {len(CHECK_SEEDS)} check seeds")
    ax.legend()
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(png, dpi=120)


if __name__ == "__main__":
    import sys
    main(sys.argv[1:])
