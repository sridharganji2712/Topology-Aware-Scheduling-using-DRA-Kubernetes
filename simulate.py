#!/usr/bin/env python3
"""Offline comparison of the placement scorers on the lab topology (discrete-event simulation).

  python3 simulate.py                      # all scorers, 2 load levels, 50 seeds, lambda sweep -> results/scoring-*.md
  python3 simulate.py --seeds 3 --tasks 40 # quicker

Every arm sees the SAME task stream per seed (same arrivals, sizes, durations). Tasks that cannot be placed wait in a
FIFO queue with backfill and are retried whenever GPUs are released. Device behaviour follows verified lab facts
(first-fit in device order, priority-based node preference, NICs shareable). This measures placement quality and
waiting, NOT speedups: the mock GPUs do no work, so there is no runtime model here (see docs/02-scoring-comparison.md).

Strictness experiments (H4, docs/06-strategies-results.md): wait for the better tier, or fall back?

  python3 simulate.py --perf-model on --policy all            # every policy vs A (immediate) -> results/strictness-*.md
  python3 simulate.py --experiment E1                         # E1..E5 or all (plan §8)
  python3 simulate.py --perf-model off --policy immediate     # == the legacy scorer comparison above (regression guard)

With --perf-model on, runtime depends on placement: actual = base * ((1 - c) + c / q), q = placement quality, c per
class (training 0.4, io_heavy 0.3, generic 0); GPU-NIC across roots costs 0.65 x same root (cost_table.yaml
perf_model). Policies (strictness/) decide Place(tier) or Wait(until); frag_aware picks the placement inside a tier;
timer events wake waiting jobs up.
"""
import argparse
import contextlib
import datetime
import heapq
import json
import math
import multiprocessing
import os
import random
import statistics

import topo
from scoring import SCORERS, frag_aware
from scoring.inventory import PERF_MODEL_COST, Inventory, candidates, capacity, cost_overrides, quality
from strictness import NEW_FROM_OLD_LABEL, POLICIES, Cfg, estimate, factor, is_place
from strictness.common import (EPS, best, feasible_tiers, job_class, make_tiers, placements, ref_quality, tier_task,
                               C_BY_CLASS)

HERE = os.path.dirname(os.path.abspath(__file__))
LOADS = {"medium": 7.0, "high": 4.0}         # mean inter-arrival time (time units); job duration is 20..60
SIZES = [(1, 0.35), (2, 0.35), (4, 0.20), (8, 0.10)]


def workload(n, inter, rng, inv0):
    tasks, t = [], 0.0
    for i in range(n):
        t += rng.expovariate(1 / inter)
        r, g = rng.random(), SIZES[-1][0]
        for size, p in SIZES:
            if r < p:
                g = size
                break
            r -= p
        task = {"id": i, "gpus": g, "needs_nic": g <= 4 and rng.random() < 0.5,
                "locality": "required" if rng.random() < 0.3 else "preferred",
                "arrive": t, "dur": rng.uniform(20, 60)}
        if not candidates(inv0, task):          # never generate a strict job the empty cluster cannot hold
            task["locality"] = "preferred"
        tasks.append(task)
    return tasks


def run(scorer, tasks, inv0, seed):
    inv, rng = inv0.copy(), random.Random(seed)
    queue, deps, recs, caps = [], [], {}, []
    i, now, end = 0, 0.0, 0.0

    def schedule(now):
        for t in list(queue):
            ranked = scorer(inv, t, rng)
            if ranked:
                p = ranked[0]
                inv.take(p)
                queue.remove(t)
                heapq.heappush(deps, (now + t["dur"], t["id"], p))
                recs[t["id"]] = {"wait": now - t["arrive"], "p": p, "t": t}

    while i < len(tasks) or deps:
        na = tasks[i]["arrive"] if i < len(tasks) else float("inf")
        nd = deps[0][0] if deps else float("inf")
        if na <= nd:
            now = na
            caps.append(capacity(inv))
            queue.append(tasks[i])
            i += 1
        else:
            now, _, p = heapq.heappop(deps)
            end = now
            inv.release(p)
        schedule(now)
    placed = list(recs.values())
    multi = [r for r in placed if r["t"]["gpus"] > 1]
    nic = [r for r in placed if r["t"]["needs_nic"]]
    strict = [r for r in placed if r["t"]["locality"] == "required"]
    waits = sorted(r["wait"] for r in placed)
    return {
        "placed_pct": 100 * len(placed) / len(tasks),
        "mean_wait": statistics.mean(waits) if waits else 0,
        "p95_wait": waits[int(0.95 * (len(waits) - 1))] if waits else 0,
        "strict_mean_wait": statistics.mean(r["wait"] for r in strict) if strict else 0,
        "colocated_pct": 100 * sum(r["p"].roots_spanned == 1 for r in multi) / len(multi) if multi else 100,
        "nic_aligned_pct": 100 * sum(r["p"].nic_aligned for r in nic) / len(nic) if nic else 100,
        "mean_quality": statistics.mean(quality(r["p"]) for r in placed) if placed else 0,
        "mean_capacity": statistics.mean(caps) if caps else 0,
        "strict_violated": sum(1 for r in strict if r["p"].roots_spanned != 1
                               or (r["t"]["needs_nic"] and not r["p"].nic_aligned)),
        "makespan": end,
    }


METRICS = [("placed_pct", "placed %", 1), ("mean_wait", "mean wait", 1), ("p95_wait", "p95 wait", 1),
           ("strict_mean_wait", "strict-job wait", 1), ("colocated_pct", "multi-GPU on 1 root %", 1),
           ("nic_aligned_pct", "GPU+NIC same root %", 1), ("mean_quality", "mean quality", 3),
           ("mean_capacity", "free capacity (frag)", 2), ("strict_violated", "strict violated", 2),
           ("makespan", "makespan", 0)]


def aggregate(runs):
    return {k: (statistics.mean(r[k] for r in runs), statistics.pstdev(r[k] for r in runs)) for k, _, _ in METRICS}


def table(rows):
    head = "| arm | " + " | ".join(lbl for _, lbl, _ in METRICS) + " |\n|---|" + "---|" * len(METRICS) + "\n"
    return head + "".join("| " + arm + " | " + " | ".join(f"{agg[k][0]:.{d}f} ± {agg[k][1]:.{d}f}" for k, _, d in METRICS)
                          + " |\n" for arm, agg in rows)


PAIRED = [("mean_wait", "Δ mean wait"), ("p95_wait", "Δ p95 wait"), ("strict_mean_wait", "Δ strict-job wait"),
          ("colocated_pct", "Δ on 1 root %"), ("mean_capacity", "Δ free capacity")]


def paired(arm_runs, base_runs):
    """Per-seed difference vs the baseline (same task stream): mean and 95% CI half-width."""
    out = {}
    for k, _ in PAIRED:
        d = [a[k] - b[k] for a, b in zip(arm_runs, base_runs)]
        half = 1.96 * statistics.stdev(d) / len(d) ** 0.5 if len(d) > 1 else 0
        out[k] = (statistics.mean(d), half)
    return out


def paired_table(rows, base):
    head = f"| arm (vs {base}) | " + " | ".join(lbl for _, lbl in PAIRED) + " |\n|---|" + "---|" * len(PAIRED) + "\n"
    return head + "".join("| " + arm + " | " + " | ".join(
        f"{p[k][0]:+.2f} ± {p[k][1]:.2f}" + (" *" if abs(p[k][0]) > p[k][1] else "") for k, _ in PAIRED) + " |\n"
        for arm, p in rows)


def legacy_main(a, outdir):
    """The original scorer comparison, unchanged (regression guard: must reproduce scoring-20261104-151349.md)."""
    inv0 = Inventory.from_topology(topo.load_topology())
    out, md = {}, []
    md.append(f"# Scorer comparison (simulation)\n\n{datetime.datetime.now():%Y-%m-%d %H:%M}, topology.yaml plain nodes "
              f"{inv0.nodes}, {len(inv0.gpus)} GPUs, {a.tasks} tasks x {a.seeds} seeds per load. Mean ± std over seeds.\n")
    for load, inter in LOADS.items():
        rows, out[load] = [], {}
        for name, mod in SCORERS.items():
            runs = [run(mod.rank, workload(a.tasks, inter, random.Random(s), inv0), inv0, s) for s in range(a.seeds)]
            out[load][name] = {"agg": aggregate(runs), "runs": runs}
            rows.append((name, out[load][name]["agg"]))
        md.append(f"\n## Load: {load} (mean inter-arrival {inter})\n\n" + table(rows))
        print(f"\n== load {load}\n" + table(rows))
        base = out[load]["dra_default"]["runs"]
        prow = [(n, paired(out[load][n]["runs"], base)) for n in SCORERS if n != "dra_default"]
        for n, p in prow:
            out[load][n]["paired_vs_dra_default"] = p
        md.append(f"\nPaired difference vs dra_default (same seeds), mean ± 95% CI; * = CI excludes 0:\n\n"
                  + paired_table(prow, "dra_default"))
        print(paired_table(prow, "dra_default"))
    # lambda sweep for frag_aware at high load
    rows, out["lambda_sweep"] = [], {}
    for lam in (0.0, 0.25, 0.5, 1.0, 2.0):
        f = lambda inv, t, rng, lam=lam: frag_aware.rank(inv, t, rng, lam)
        runs = [run(f, workload(a.tasks, LOADS["high"], random.Random(s), inv0), inv0, s) for s in range(a.seeds)]
        out["lambda_sweep"][str(lam)] = {"agg": aggregate(runs)}
        rows.append((f"frag_aware λ={lam}", aggregate(runs)))
    md.append("\n## frag_aware λ sweep (high load)\n\n" + table(rows))
    print("\n== lambda sweep (high)\n" + table(rows))
    os.makedirs(outdir, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    base = os.path.join(outdir, f"scoring-{stamp}")
    open(base + ".md", "w").write("".join(md))
    json.dump({"args": {"seeds": a.seeds, "tasks": a.tasks},
               "results": {ld: {arm: {k: v[k] for k in ("agg", "paired_vs_dra_default") if k in v}
                                for arm, v in d.items()} for ld, d in out.items()}},
              open(base + ".json", "w"), indent=1)
    print(f"\nsaved {os.path.relpath(base, HERE)}.md and .json")
    return base + ".md"


# ================================================================================ strictness experiments (H4)
def enrich(tasks, seed, inv0, perf, sigma=0.0, bias=1.0, c_scale=1.0):
    """Add the strictness fields (plan §3): cls, base, c, est, tiers, arrived, q_ref. Uses its OWN seeded RNG stream,
    so workload() draws are unchanged and every arm sees the same estimation noise for a seed.
    est = base * lognormal(0, sigma) * bias (sigma = 0 and bias = 1 give est == base exactly)."""
    rng = random.Random(f"est-{seed}")
    out = []
    for t in tasks:
        j = dict(t)
        j["cls"] = job_class(t["gpus"], t["needs_nic"])
        j["base"] = t["dur"]
        j["c"] = min(1.0, C_BY_CLASS[j["cls"]] * c_scale) if perf else 0.0
        j["est"] = estimate.noisy(j["base"], rng, sigma, bias)
        j["tiers"] = make_tiers(t["gpus"], t["needs_nic"], t["locality"], inv0)
        j["arrived"] = t["arrive"]
        j["q_ref"] = ref_quality(j, inv0)
        out.append(j)
    return out


def remaining_estimate(est, elapsed):
    """A running job's remaining time from its estimate (no progress reports in the simulator); once past the
    estimate, assume it runs as long again (heavy-tail rule, strictness/estimate.py)."""
    return estimate.remaining(est, elapsed)[0]


def run_policy(decide, tasks, inv0, seed, cfg, keep_jobs=False):
    """Event-driven run: arrivals, completions and timers. On every event the queue is scanned FIFO with backfill
    (as in run()); each job gets decide(...) -> Place(tier) (frag_aware picks the placement inside the tier) or
    Wait(until) (a timer at `until`). Runtime = base * factor(c, quality) (c = 0 when the perf model is off).
    Drives run_policy_steps(); the policies A, B, C never ask for an agent action, so it never pauses.
    keep_jobs=True adds result["jobs"] (one record per placed job, by id); it changes nothing else."""
    gen = run_policy_steps(decide, tasks, inv0, seed, cfg, keep_jobs)
    try:
        next(gen)
    except StopIteration as stop:
        return stop.value[0]
    gen.close()
    raise RuntimeError("run_policy: the policy asked for an agent action (Ask); drive run_policy_steps() instead")


def run_policy_steps(decide, tasks, inv0, seed, cfg, keep_jobs=False):
    """run_policy() as a generator (plan 11 P2: the steppable engine for RL training).

    When decide() returns an Ask (strictness/rl.py, training mode: only in the dilemma state), the run PAUSES and
    yields a context dict (job, now, inv, running, ahead, queue, cfg, area, in_system); the caller sends back an action
    (Ask.FALL_BACK or Ask.WAIT) and the run continues with ask.fall_back or ask.wait as the decision. A decide() that
    never returns an Ask never yields, so it follows exactly the old code path.
    area = integral over time of the number of jobs in the system (arrived, not finished) up to `now`; over a whole
    episode it equals the sum of all JCTs (the RL reward of plan 11 D4 is minus its increments).
    Returns (result dict as run_policy, final area)."""
    inv = inv0.copy()
    queue, deps, timers, recs, caps = [], [], [], {}, []
    pending, running, vol = {}, {}, {}
    i, now, end, wakeups = 0, 0.0, 0.0, 0
    area, in_sys = 0.0, 0
    busy_area, stranded_area, stranded_now = 0.0, 0.0, 0     # GPU-time busy; GPU-time stranded (see stranded())
    place_rng = random.Random(f"place-{seed}") if cfg.scorer != "frag_aware" else None

    def place_in_tier(t, tier):
        """The placement inside the chosen tier: frag_aware (default, the old path) or a baseline scorer."""
        if cfg.scorer == "frag_aware":
            return best(inv, t, tier, cfg.lam)
        ranked = SCORERS[cfg.scorer].rank(inv, tier_task(t, tier), place_rng)
        if not ranked:
            raise AssertionError(f"{cfg.scorer}: no placement in feasible tier {tier}")
        return ranked[0]

    def stranded():
        """Free GPUs that NO queued job can use in any of its tiers right now (0 when nobody waits). GPUs of one PCIe
        root are interchangeable, so a free GPU counts as usable when some feasible placement of a queued job takes a
        GPU from its root."""
        if not queue:
            return 0
        usable = set()
        for t in queue:
            for k in range(len(t["tiers"])):
                for p in placements(inv, t, k):
                    usable |= {(g.node, g.root) for g in p.gpus}
        return sum(1 for g in inv.gpus if (g.node, g.name) not in inv.used and (g.node, g.root) not in usable)

    def advance(to):
        nonlocal area, busy_area, stranded_area
        dt = to - now
        area += in_sys * dt
        busy_area += len(inv.used) * dt
        stranded_area += stranded_now * dt

    def schedule(now):
        for t in list(queue):
            snap = [(now + remaining_estimate(r["t"]["est"], now - r["start"]), r["p"]) for r in running.values()]
            ahead = queue[:queue.index(t)]
            d = decide(t, now, inv, snap, cfg, ahead)   # jobs ahead: used only by C (and the RL features)
            if type(d).__name__ == "Ask":             # training only: pause and let the agent choose
                action = yield {"job": t, "now": now, "inv": inv, "running": snap, "ahead": ahead, "queue": queue,
                                "cfg": cfg, "area": area, "in_system": in_sys, "ask": d}
                d = d.fall_back if action == d.FALL_BACK else d.wait
            v = vol.setdefault(t["id"], [0.0, None])  # voluntary wait: waiting although some tier was feasible
            if v[1] is not None:
                v[0] += now - v[1]
                v[1] = None
            if is_place(d):                           # a Place from any (self-contained) policy file
                p = place_in_tier(t, d.tier)
                inv.take(p)
                queue.remove(t)
                q = quality(p)
                actual = t["base"] * factor(t["c"], q)
                heapq.heappush(deps, (now + actual, t["id"], p))
                running[t["id"]] = {"start": now, "t": t, "p": p}
                recs[t["id"]] = {"wait": now - t["arrive"], "p": p, "t": t, "tier": d.tier, "actual": actual, "q": q}
            else:
                if feasible_tiers(inv, t):
                    v[1] = now
                if d.until is not None and d.until > now + EPS and d.until < pending.get(t["id"], math.inf):
                    pending[t["id"]] = d.until
                    heapq.heappush(timers, (d.until, t["id"]))

    while i < len(tasks) or deps or timers:
        na = tasks[i]["arrive"] if i < len(tasks) else math.inf
        nd = deps[0][0] if deps else math.inf
        nt = timers[0][0] if timers else math.inf
        if na <= nd and na <= nt:
            advance(na)
            now = na
            in_sys += 1
            caps.append(capacity(inv))
            queue.append(tasks[i])
            i += 1
        elif nd <= nt:
            td, jid, p = heapq.heappop(deps)
            advance(td)
            now = td
            in_sys -= 1
            end = now
            inv.release(p)
            running.pop(jid)
        else:
            tt, jid = heapq.heappop(timers)
            advance(tt)
            now = tt
            if pending.get(jid) != now:
                continue                              # superseded by an earlier timer
            del pending[jid]
            if not any(t["id"] == jid for t in queue):
                continue                              # already placed
            wakeups += 1
        yield from schedule(now)
        stranded_now = stranded()                     # holds until the next event
    t0 = tasks[0]["arrive"] if tasks else 0.0         # utilisation window: first arrival -> last completion
    window = len(inv.gpus) * (end - t0) if end > t0 else 0.0
    placed = list(recs.values())
    multi = [r for r in placed if r["t"]["gpus"] > 1]
    nic = [r for r in placed if r["t"]["needs_nic"]]
    strict = [r for r in placed if r["t"]["locality"] == "required"]
    ladder = [r for r in placed if len(r["t"]["tiers"]) > 1]
    fb = [r for r in ladder if r["tier"] > 0]
    waits = sorted(r["wait"] for r in placed)
    jct = sorted(r["wait"] + r["actual"] for r in placed)
    pick = lambda xs: xs[int(0.95 * (len(xs) - 1))] if xs else 0
    result = {
        "placed_pct": 100 * len(placed) / len(tasks),
        "mean_jct": statistics.mean(jct) if jct else 0,
        "p95_jct": pick(jct),
        "mean_slowdown": statistics.mean((r["wait"] + r["actual"]) / r["t"]["base"] for r in placed) if placed else 0,
        "tier1_pct": 100 * (len(ladder) - len(fb)) / len(ladder) if ladder else 100,
        "fallbacks": len(fb),
        "fb_wait": statistics.mean(r["wait"] for r in fb) if fb else 0,
        "wakeups": wakeups,
        "mean_wait": statistics.mean(waits) if waits else 0,
        "p95_wait": pick(waits),
        "strict_mean_wait": statistics.mean(r["wait"] for r in strict) if strict else 0,
        "colocated_pct": 100 * sum(r["p"].roots_spanned == 1 for r in multi) / len(multi) if multi else 100,
        "nic_aligned_pct": 100 * sum(r["p"].nic_aligned for r in nic) / len(nic) if nic else 100,
        "mean_quality": statistics.mean(r["q"] for r in placed) if placed else 0,
        "mean_capacity": statistics.mean(caps) if caps else 0,
        "strict_violated": sum(1 for r in strict if r["p"].roots_spanned != 1
                               or (r["t"]["needs_nic"] and not r["p"].nic_aligned)),
        "required_fallbacks": sum(r["tier"] > 0 for r in strict),
        "max_vol_wait": max((v[0] for v in vol.values()), default=0.0),
        "wmax": cfg.wmax,
        "makespan": end,
        "sub": subgroup_stats(placed, len(tasks)),
        # evaluation metrics (2026-11-29), measured over the window first arrival -> last completion:
        "util_pct": 100 * busy_area / window if window else 0.0,             # GPU-time busy / GPU-time available
        "stranded_gpus": stranded_area / (end - t0) if end > t0 else 0.0,   # mean free GPUs no queued job can use
        "throughput": len(placed) / (end - t0) if end > t0 else 0.0,        # jobs completed per time unit
    }
    if keep_jobs:                                     # per-job records (two-configuration report); read-only extract
        result["jobs"] = [{"id": r["t"]["id"], "cls": r["t"]["cls"], "gpus": r["t"]["gpus"],
                           "needs_nic": r["t"]["needs_nic"], "locality": r["t"]["locality"],
                           "tiers": list(r["t"]["tiers"]), "tier": r["tier"], "tier_name": r["t"]["tiers"][r["tier"]],
                           "arrive": r["t"]["arrive"], "base": r["t"]["base"], "wait": r["wait"],
                           "runtime": r["actual"], "jct": r["wait"] + r["actual"], "quality": r["q"],
                           "node": r["p"].node, "roots_spanned": r["p"].roots_spanned,
                           "nic_aligned": r["p"].nic_aligned}
                          for r in sorted(placed, key=lambda r: r["t"]["id"])]
    return result, area


# FU2: subgroups are defined from the JOB (its ladder and class), never from what happened to it, so they are the
# same jobs in every arm of a seed and per-seed pairing stays valid.
SUBGROUPS = {
    "two_tier": lambda t: len(t["tiers"]) == 2,
    "two_tier.training": lambda t: len(t["tiers"]) == 2 and t["cls"] == "training",
    "two_tier.io_heavy": lambda t: len(t["tiers"]) == 2 and t["cls"] == "io_heavy",
    "one_tier": lambda t: len(t["tiers"]) != 2,
}
SUB_METRICS = [("jct", "JCT"), ("slowdown", "slowdown"), ("wait", "wait")]


def subgroup_stats(placed, n_tasks):
    out = {}
    for g, member in SUBGROUPS.items():
        rs = [r for r in placed if member(r["t"])]
        out[g] = {"n": len(rs), "share": 100 * len(rs) / n_tasks,
                  "jct": statistics.mean(r["wait"] + r["actual"] for r in rs) if rs else None,
                  "slowdown": statistics.mean((r["wait"] + r["actual"]) / r["t"]["base"] for r in rs) if rs else None,
                  "wait": statistics.mean(r["wait"] for r in rs) if rs else None}
    return out


_INV0 = None


def _inv0():
    global _INV0
    if _INV0 is None:
        _INV0 = Inventory.from_topology(topo.load_topology())
    return _INV0


def run_one(spec):
    """One (arm, setting, seed) run. spec: dict(policy, cfg, inter, perf, sigma, bias, c_scale, seed, tasks)."""
    inv0 = _inv0()
    ctx = cost_overrides(PERF_MODEL_COST) if spec["perf"] else contextlib.nullcontext()
    with ctx:
        tasks = enrich(workload(spec["tasks"], spec["inter"], random.Random(spec["seed"]), inv0), spec["seed"], inv0,
                       spec["perf"], spec["sigma"], spec["bias"], spec["c_scale"])
        return run_policy(POLICIES[spec["policy"]].decide, tasks, inv0, spec["seed"], Cfg(**spec["cfg"]))


def run_grid(specs, procs):
    if procs <= 1:
        return [run_one(s) for s in specs]
    with multiprocessing.get_context("fork").Pool(procs) as pool:
        return pool.map(run_one, specs, chunksize=max(1, len(specs) // (procs * 8)))


S_METRICS = [("mean_jct", "mean JCT", 1), ("p95_jct", "p95 JCT", 1), ("mean_slowdown", "slowdown", 3),
             ("tier1_pct", "tier-1 %", 1), ("fallbacks", "fallbacks", 2), ("fb_wait", "fallback wait", 1),
             ("wakeups", "timer wake-ups", 1), ("mean_wait", "mean wait", 1), ("p95_wait", "p95 wait", 1),
             ("strict_mean_wait", "strict wait", 1), ("colocated_pct", "multi-GPU on 1 root %", 1),
             ("nic_aligned_pct", "GPU+NIC same root %", 1), ("mean_quality", "quality", 3),
             ("mean_capacity", "free capacity", 2), ("strict_violated", "strict violated", 2),
             ("max_vol_wait", "max voluntary wait", 1)]
S_PAIRED = [("mean_jct", "Δ mean JCT"), ("p95_jct", "Δ p95 JCT"), ("mean_slowdown", "Δ slowdown"),
            ("tier1_pct", "Δ tier-1 %"), ("mean_wait", "Δ mean wait"), ("fallbacks", "Δ fallbacks")]


def s_aggregate(runs):
    return {k: (statistics.mean(r[k] for r in runs), statistics.pstdev(r[k] for r in runs)) for k, _, _ in S_METRICS}


def s_table(rows):
    head = "| arm | " + " | ".join(lbl for _, lbl, _ in S_METRICS) + " |\n|---|" + "---|" * len(S_METRICS) + "\n"
    return head + "".join("| " + arm + " | " + " | ".join(f"{agg[k][0]:.{d}f} ± {agg[k][1]:.{d}f}" for k, _, d in S_METRICS)
                          + " |\n" for arm, agg in rows)


def s_paired(arm_runs, base_runs):
    out = {}
    for k, _ in S_PAIRED:
        d = [a[k] - b[k] for a, b in zip(arm_runs, base_runs)]
        half = 1.96 * statistics.stdev(d) / len(d) ** 0.5 if len(d) > 1 else 0
        out[k] = (statistics.mean(d), half)
    return out


def s_paired_table(rows, base, holm=None):
    """* = uncorrected 95% CI excludes 0; † = significant after Holm-Bonferroni within the family (HOLM_METRICS only)."""
    holm = holm or {}
    head = f"| arm (vs {base}) | " + " | ".join(lbl for _, lbl in S_PAIRED) + " |\n|---|" + "---|" * len(S_PAIRED) + "\n"
    return head + "".join("| " + arm + " | " + " | ".join(
        f"{p[k][0]:+.2f} ± {p[k][1]:.2f}" + (" *" if abs(p[k][0]) > p[k][1] else "")
        + (" †" if holm.get(arm, {}).get(k) else "") for k, _ in S_PAIRED) + " |\n"
        for arm, p in rows)


# FU3: multiple-comparison correction. p from the same normal approximation as the CIs; Holm-Bonferroni at 0.05 within
# a family = all arm-vs-A comparisons of ONE metric in ONE table (one experiment x load x setting row; for the
# subgroup tables also one subgroup column).
HOLM_ALPHA = 0.05
HOLM_METRICS = ("mean_jct", "tier1_pct")


def p_value(diffs):
    """Two-sided p of the paired mean difference: z = mean / (sd / sqrt(n)), p = 2 (1 - Phi(|z|))."""
    n = len(diffs)
    if n < 2:
        return 1.0
    m, sd = statistics.mean(diffs), statistics.stdev(diffs)
    if sd == 0:
        return 1.0 if m == 0 else 0.0
    return math.erfc(abs(m / (sd / math.sqrt(n))) / math.sqrt(2))


def holm(pvals, alpha=HOLM_ALPHA):
    """Holm-Bonferroni step-down: {key: p} -> {key: significant?}."""
    out = {k: False for k in pvals}
    items = sorted(pvals.items(), key=lambda kv: kv[1])
    for i, (k, p) in enumerate(items):
        if p <= alpha / (len(items) - i):
            out[k] = True
        else:
            break
    return out


def s_pvalues(arm_runs, base_runs):
    return {k: p_value([a[k] - b[k] for a, b in zip(arm_runs, base_runs)]) for k, _ in S_PAIRED}


def holm_family(pv, metrics=HOLM_METRICS):
    """pv: {arm: {metric: p}} for one table -> {arm: {metric: holm significant}} (one family per metric)."""
    out = {arm: {} for arm in pv}
    for k in metrics:
        sig = holm({arm: pv[arm][k] for arm in pv})
        for arm, s in sig.items():
            out[arm][k] = s
    return out


def sub_paired(arm_runs, base_runs, g, m):
    """Per seed: subgroup mean in the arm minus subgroup mean in A (seeds where the subgroup is empty are skipped;
    the subgroup is the same set of jobs in both arms). -> (mean, 95% CI half-width, per-seed diffs)."""
    d = [a["sub"][g][m] - b["sub"][g][m] for a, b in zip(arm_runs, base_runs) if b["sub"][g]["n"]]
    if not d:
        return 0.0, 0.0, d
    half = 1.96 * statistics.stdev(d) / len(d) ** 0.5 if len(d) > 1 else 0.0
    return statistics.mean(d), half, d


def sub_tables(runs, arm_names, base, title):
    """FU2 subgroup tables (post-hoc secondary analysis) for one load/setting. -> (markdown, json)."""
    groups = list(SUBGROUPS)
    shares = {g: statistics.mean(r["sub"][g]["share"] for r in runs[base]) for g in groups}
    js = {"shares": shares, "agg": {}, "paired_vs_A": {}}
    md = [f"\n##### Subgroups (post-hoc secondary analysis): {title}\n\n| subgroup | share of all jobs % (mean over seeds) |\n"
          "|---|---|\n" + "".join(f"| {g} | {shares[g]:.1f} |\n" for g in groups)]
    head = "| arm | " + " | ".join(f"{g} {lbl}" for g in groups for _, lbl in SUB_METRICS) + " |\n|---|" \
        + "---|" * (len(groups) * len(SUB_METRICS)) + "\n"
    rows = []
    for arm in arm_names:
        agg = {g: {m: statistics.mean(r["sub"][g][m] for r in runs[arm] if r["sub"][g]["n"]) for m, _ in SUB_METRICS}
               for g in groups}
        js["agg"][arm] = agg
        rows.append(f"| {arm} | " + " | ".join(f"{agg[g][m]:.{3 if m == 'slowdown' else 1}f}" for g in groups
                                                for m, _ in SUB_METRICS) + " |\n")
    md.append("\nAbsolute means:\n\n" + head + "".join(rows))
    js["p_vs_A"], js["holm_vs_A"] = {}, {}
    others = [arm for arm in arm_names if arm != base]
    for m, lbl in SUB_METRICS:
        js["paired_vs_A"][m], js["p_vs_A"][m] = {}, {}
        cells = {arm: {} for arm in others}
        for arm in others:
            js["p_vs_A"][m][arm] = {}
            for g in groups:
                mean, half, d = sub_paired(runs[arm], runs[base], g, m)
                cells[arm][g] = (mean, half)
                js["p_vs_A"][m][arm][g] = p_value(d)
            js["paired_vs_A"][m][arm] = cells[arm]
        # one Holm family per (metric, subgroup column)
        sig = {g: holm({arm: js["p_vs_A"][m][arm][g] for arm in others}) for g in groups}
        js["holm_vs_A"][m] = {arm: {g: sig[g][arm] for g in groups} for arm in others}
        lines = [f"| {arm} | " + " | ".join(
            f"{cells[arm][g][0]:+.2f} ± {cells[arm][g][1]:.2f}" + (" *" if abs(cells[arm][g][0]) > cells[arm][g][1] else "")
            + (" †" if sig[g][arm] else "") for g in groups) + " |\n" for arm in others]
        md.append(f"\nPaired Δ {lbl} vs {base} per subgroup (mean ± 95% CI; * = CI excludes 0; † = Holm-significant "
                  f"within the column):\n\n| arm vs {base} | " + " | ".join(groups) + " |\n|---|" + "---|" * len(groups)
                  + "\n" + "".join(lines))
    return "".join(md), js


def subgroup_sanity(runs, base, label):
    """FU2 checks: shares add up; the all-job Δ equals the share-weighted subgroup Δs, per seed."""
    out = []
    ok_share = all(abs(r["sub"]["two_tier"]["share"] + r["sub"]["one_tier"]["share"] - 100) < 1e-9 and
                   abs(r["sub"]["two_tier.training"]["share"] + r["sub"]["two_tier.io_heavy"]["share"]
                       - r["sub"]["two_tier"]["share"]) < 1e-9 for rs in runs.values() for r in rs)
    out.append((f"{label}: subgroup shares add up to 100% (two_tier + one_tier; training + io_heavy = two_tier)",
                ok_share, ""))
    worst = 0.0
    for arm, rs in runs.items():
        for a, b in zip(rs, runs[base]):
            d_all = a["mean_jct"] - b["mean_jct"]
            comb = sum(b["sub"][g]["share"] / 100 * (a["sub"][g]["jct"] - b["sub"][g]["jct"])
                       for g in ("two_tier", "one_tier") if b["sub"][g]["n"])
            worst = max(worst, abs(d_all - comb))
    out.append((f"{label}: all-job Δ JCT = share-weighted subgroup Δ JCT, per seed", worst < 1e-9,
                f"max |difference| {worst:.2e}"))
    return out


ARM_A = ("A", "immediate", {})
ARM_B = ("B", "completion", {})                     # was "D" up to 2026-11-22
ARM_C = ("C", "completion_q", {})                   # was "D+" up to 2026-11-22 (FU5)
# The policies kept (2026-11-28). Removed, by their OLD labels: B(5/10/20) delay, C(0.005/0.01/0.02) expected_wait,
# F skirental, F_r skirental_rand; their results stay in results/strictness-20261122-*.json and docs/06, docs/08.
ARMS = [ARM_A, ARM_B, ARM_C]
# CAUTION: in the reference reports B/C were "delay"/"expected_wait"; their D/D+ are today's B/C (NEW_FROM_OLD_LABEL).
ARMS_E1 = ARMS
REMOVED_ARMS = {"B(5)", "B(10)", "B(20)", "C(0.005)", "C(0.01)", "C(0.02)", "F", "F_r"}


def compare(arms, a, setting, label="", subgroups=False):
    """Run arms (label, policy, cfg) for both loads under one setting; paired vs the first arm (A).
    subgroups=True adds the FU2 subgroup tables. -> (markdown, json dict). setting: perf, sigma, bias, c_scale, cfg."""
    md, js = [], {}
    for load, inter in LOADS.items():
        specs, keys = [], []
        for name, pol, cfg in arms:
            for s in range(a.seeds):
                specs.append(dict(policy=pol, cfg={**setting.get("cfg", {}), **cfg}, inter=inter, perf=setting["perf"],
                                  sigma=setting["sigma"], bias=setting["bias"], c_scale=setting["c_scale"],
                                  seed=s, tasks=a.tasks))
                keys.append(name)
        res = run_grid(specs, a.procs)
        runs = {name: [r for k, r in zip(keys, res) if k == name] for name, _, _ in arms}
        rows = [(name, s_aggregate(runs[name])) for name, _, _ in arms]
        base = arms[0][0]
        prow = [(name, s_paired(runs[name], runs[base])) for name, _, _ in arms[1:]]
        pv = {name: s_pvalues(runs[name], runs[base]) for name, _, _ in arms[1:]}
        hm = holm_family(pv)
        md.append(f"\n#### {label}load {load} (mean inter-arrival {inter})\n\n" + s_table(rows)
                  + f"\nPaired difference vs {base} (same seeds), mean ± 95% CI; * = CI excludes 0 (uncorrected); "
                    f"† = significant after Holm-Bonferroni (α = {HOLM_ALPHA}) within this table, for Δ mean JCT and "
                    f"Δ tier-1 %:\n\n" + s_paired_table(prow, base, hm))
        js[load] = {"agg": dict(rows), "paired_vs_A": dict(prow), "p_vs_A": pv, "holm_vs_A": hm, "runs": runs}
        if subgroups:
            m, sj = sub_tables(runs, [n for n, _, _ in arms], base, f"{label}load {load}")
            md.append(m)
            js[load]["subgroups"] = sj
        print(f"  {label}load {load}: " + ", ".join(f"{n} JCT {agg['mean_jct'][0]:.1f}" for n, agg in rows), flush=True)
    return "".join(md), js


def setting(a, **kw):
    s = dict(perf=a.perf_model == "on", sigma=a.sigma, bias=a.bias, c_scale=a.c_scale, cfg={"wmax": a.wmax})
    s.update(kw)
    return s


def experiment_e1(a):
    md, js = compare(ARMS_E1, a, setting(a, perf=True, sigma=0.0, bias=1.0, c_scale=1.0), subgroups=True)
    return "\n## E1: all policies (perf model on, σ = 0, bias = 1)\n" + md, js


def experiment_e2(a):
    arms = ARMS
    md, js = ["\n## E2: estimation noise (perf model on), B and C with A as reference\n"], {}
    for sigma in (0.0, 0.5, 1.0):
        for bias in (1.0, 2.0, 5.0):
            m, j = compare(arms, a, setting(a, perf=True, sigma=sigma, bias=bias, c_scale=1.0), f"σ = {sigma}, bias = {bias}, ")
            md.append(m)
            js[f"sigma={sigma},bias={bias}"] = j
    return "".join(md), js


def experiment_e3(a):
    arms = ARMS
    md, js = ["\n## E3: sensitivity to the communication fraction c (all c scaled; σ = 0)\n"], {}
    for scale in (0.0, 0.5, 1.0, 1.5):
        m, j = compare(arms, a, setting(a, perf=True, sigma=0.0, bias=1.0, c_scale=scale), f"c × {scale}, ",
                       subgroups=True)
        md.append(m)
        js[f"c_scale={scale}"] = j
    return "".join(md), js


def experiment_e4(a):
    arms = ARMS
    md, js = ["\n## E4: W_max sensitivity (perf model on, σ = 0)\n"], {}
    for wmax in (60.0, 120.0, 240.0):
        m, j = compare(arms, a, setting(a, perf=True, sigma=0.0, bias=1.0, c_scale=1.0, cfg={"wmax": wmax}),
                       f"W_max = {wmax:g}, ")
        md.append(m)
        js[f"wmax={wmax:g}"] = j
    return "".join(md), js


def engine_equivalence(a):
    """The new event engine with policy A and the perf model off must reproduce the legacy run(frag_aware) metrics
    seed by seed (no timers are ever set by A, frag_aware ranks a tier-1 placement first whenever one exists)."""
    keys = ("placed_pct", "mean_wait", "p95_wait", "strict_mean_wait", "colocated_pct", "nic_aligned_pct",
            "mean_quality", "mean_capacity", "strict_violated", "makespan")
    inv0, mism, n = _inv0(), [], 0
    for load, inter in LOADS.items():
        for s in range(a.seeds):
            tasks = workload(a.tasks, inter, random.Random(s), inv0)
            old = run(frag_aware.rank, tasks, inv0, s)
            new = run_policy(POLICIES["immediate"].decide, enrich(tasks, s, inv0, False), inv0, s, Cfg())
            n += 1
            bad = [k for k in keys if old[k] != new[k]]
            if bad:
                mism.append((load, s, bad))
    return n, mism


def experiment_e5(a):
    """Regression: legacy report (perf off, immediate) vs scoring-20261104-151349.md, plus engine equivalence."""
    tmp = os.path.join(a.outdir, f".e5-legacy-{os.getpid()}")
    new = legacy_main(argparse.Namespace(seeds=50, tasks=60), tmp)
    ref = os.path.join(HERE, "results", "scoring-20261104-151349.md")
    strip3 = lambda p: [l for i, l in enumerate(open(p).read().splitlines()) if i != 2]
    identical = strip3(new) == strip3(ref)
    for f in os.listdir(tmp):
        os.remove(os.path.join(tmp, f))
    os.rmdir(tmp)
    n, mism = engine_equivalence(a)
    md = ("\n## E5: regression\n\n"
          f"- Legacy report (`--perf-model off --policy immediate`, 50 seeds × 60 tasks) vs `scoring-20261104-151349.md`, "
          f"ignoring line 3 (timestamp): **{'IDENTICAL' if identical else 'DIFFERENT'}**\n"
          f"- New event engine (policy A, perf model off) vs legacy `run(frag_aware)`, per seed and load, on "
          f"wait/p95/strict wait/co-location/NIC alignment/quality/capacity/violations/makespan: "
          f"**{n - len(mism)}/{n} identical**" + (f" (mismatches: {mism[:5]})" if mism else "") + "\n")
    return md, {"legacy_identical": identical, "engine_runs": n, "engine_mismatches": mism}


EXPERIMENTS = {"E1": experiment_e1, "E2": experiment_e2, "E3": experiment_e3, "E4": experiment_e4, "E5": experiment_e5}


def sanity(results):
    """Plan §7.2 checks on whatever experiments ran. -> list of (check, ok, detail)."""
    out = []
    every = []
    for ex, js in results.items():
        if ex == "E5":
            continue
        blocks = js.values() if ex != "E1" and ex != "single" else [js]
        for blk in blocks:
            for load, d in blk.items():
                for arm, runs in d["runs"].items():
                    every.append((ex, load, arm, runs))
    if every:
        req = sum(r["required_fallbacks"] for *_, runs in every for r in runs)
        out.append(("no required job placed on a fallback tier (all arms, all runs)", req == 0, f"{req} found"))
        viol = sum(r["strict_violated"] for *_, runs in every for r in runs)
        out.append(("no strict (required) job without its topology guarantee", viol == 0, f"{viol} found"))
        worst = max((r["max_vol_wait"], r["wmax"], ex, load, arm) for ex, load, arm, runs in every for r in runs)
        wmax_ok = all(r["max_vol_wait"] <= r["wmax"] + 1e-6 for ex, load, arm, runs in every for r in runs)
        out.append(("W_max respected: voluntary wait (waiting while a tier was feasible) <= the run's W_max", wmax_ok,
                    f"max {worst[0]:.2f} (W_max {worst[1]:g}; {worst[2]} {worst[3]} {worst[4]})"))
        ex0, load0, arm0, runs0 = every[0]
        zero = s_paired(runs0, runs0)
        out.append(("paired difference of A against itself is exactly 0",
                    all(v == (0, 0) for v in zero.values()), str({k: v[0] for k, v in zero.items()})))
    if "E1" in results:
        med = results["E1"]["medium"]["agg"]
        d, a_ = med["B"]["mean_jct"][0], med["A"]["mean_jct"][0]
        out.append(("σ = 0: B mean JCT <= A mean JCT at medium load (E1)", d <= a_ + 1e-9, f"B {d:.2f} vs A {a_:.2f}"))
    if "E3" in results:
        blk = results["E3"]["c_scale=0.0"]
        for load in LOADS:
            for arm in ("B", "C"):
                m, h = blk[load]["paired_vs_A"][arm]["mean_jct"]
                out.append((f"c = 0 ({load}): {arm} behaves like A (Δ mean JCT CI includes 0)", abs(m) <= h + 1e-9,
                            f"Δ {m:+.3f} ± {h:.3f}"))
                runs = blk[load]["runs"]
                worst = max(abs(d) for g in SUBGROUPS for m_, _ in SUB_METRICS
                            for d in sub_paired(runs[arm], runs["A"], g, m_)[2])
                out.append((f"FU2 c = 0 ({load}): {arm} Δ is exactly 0 in every subgroup (JCT, slowdown, wait)",
                            worst == 0.0, f"max |Δ| {worst:.2e}"))
    # FU2: shares and the per-seed decomposition, on every table that has subgroups
    for ex, js in results.items():
        if ex not in ("E1", "E3"):
            continue
        blocks = {"": js} if ex == "E1" else js
        for key, blk in blocks.items():
            for load, d in blk.items():
                if "subgroups" in d:
                    out += subgroup_sanity(d["runs"], "A", f"FU2 {ex} {key} {load}".replace("  ", " "))
    out += rule4_check(results)
    if "E5" in results:
        out.append(("E5 legacy report identical", results["E5"]["legacy_identical"], ""))
        out.append(("E5 new engine == legacy per seed", not results["E5"]["engine_mismatches"],
                    f"{results['E5']['engine_runs']} runs"))
    return out


RULE4_REFS = [os.path.join(HERE, "results", f)
               for f in ("strictness-20261122-134924.json", "strictness-20261122-144220.json")]


def rule4_check(results):
    """Plan 07 rule 4: every arm still in the code must reproduce its aggregates in the reference reports exactly
    (E1-E4, every setting and load; only full 50 x 60 runs are comparable). Arms of the policies removed on
    2026-11-28 (REMOVED_ARMS) are skipped by name; any other missing arm counts as a difference."""
    out = []
    for path in RULE4_REFS:
        if not os.path.exists(path):
            continue
        ref = json.load(open(path))["results"]
        compared, diffs = 0, []
        for ex in ("E1", "E2", "E3", "E4"):
            if ex not in results or ex not in ref:
                continue
            pairs = [("", ref[ex], results[ex])] if ex == "E1" else \
                [(k, ref[ex][k], results[ex].get(k)) for k in ref[ex]]
            for key, old, new in pairs:
                for load in ("medium", "high"):
                    if not new or load not in new:
                        continue
                    for arm, agg in old[load]["agg"].items():
                        if arm in REMOVED_ARMS:
                            continue
                        compared += 1
                        new_arm = NEW_FROM_OLD_LABEL.get(arm, arm)     # old D -> B, old D+ -> C
                        got = new[load]["agg"].get(new_arm)
                        if got is None or any(list(got[m]) != v for m, v in agg.items()):
                            diffs.append(f"{ex} {key} {load} {arm}->{new_arm}")
        if compared:
            out.append((f"rule 4: kept arms unchanged vs {os.path.basename(path)} ({compared} arm tables)",
                        not diffs, ", ".join(diffs[:5])))
    return out


def strip_runs(js):
    if isinstance(js, dict):
        return {k: strip_runs(v) for k, v in js.items() if k != "runs"}
    return js


def strictness_main(a):
    t0 = datetime.datetime.now()
    md = [f"# Strictness policies (simulation)\n\n{t0:%Y-%m-%d %H:%M}, topology.yaml plain nodes {_inv0().nodes}, "
          f"{len(_inv0().gpus)} GPUs, {a.tasks} tasks x {a.seeds} seeds per load. Mean ± std over seeds. "
          f"JCT = wait + actual runtime; slowdown = JCT / base runtime; tier-1 % and fallbacks over jobs with a "
          f"2-tier ladder; voluntary wait = time spent waiting while some tier was feasible.\n"]
    results = {}
    if a.experiment:
        names = list(EXPERIMENTS) if a.experiment == "all" else [a.experiment]
        for ex in names:
            print(f"== {ex}", flush=True)
            m, js = EXPERIMENTS[ex](a)
            md.append(m)
            results[ex] = js
    else:
        pols = list(POLICIES) if a.policy == "all" else [a.policy]
        arms = [ARM_A] + [(p, p, {}) for p in pols if p != "immediate"]
        s = setting(a)
        m, js = compare(arms, a, s)
        md.append(f"\n## Policies vs A (perf model {a.perf_model}, σ = {a.sigma}, bias = {a.bias}, c × {a.c_scale}, "
                  f"W_max = {a.wmax:g})\n" + m)
        results["single"] = js
    checks = sanity(results)
    md.append("\n## Sanity checks (plan §7.2)\n\n| check | result | detail |\n|---|---|---|\n"
              + "".join(f"| {c} | {'PASS' if ok else 'FAIL'} | {d} |\n" for c, ok, d in checks))
    md.append(f"\nCommand: `python3 simulate.py {' '.join(a.argv)}` ({(datetime.datetime.now() - t0).seconds} s)\n")
    os.makedirs(a.outdir, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    base = os.path.join(a.outdir, f"strictness-{stamp}")
    open(base + ".md", "w").write("".join(md))
    json.dump({"args": {k: v for k, v in vars(a).items() if k != "argv"}, "sanity": checks,
               "results": strip_runs(results)}, open(base + ".json", "w"), indent=1, default=str)
    print("".join(md[-2:]))
    print(f"saved {os.path.relpath(base, HERE)}.md and .json")
    return base + ".md", checks


def main(argv=None):
    import sys
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seeds", type=int, default=50)
    ap.add_argument("--tasks", type=int, default=60)
    ap.add_argument("--policy", default="immediate", choices=list(POLICIES) + ["all"])
    ap.add_argument("--perf-model", default="off", choices=["on", "off"])
    ap.add_argument("--wmax", type=float, default=120.0, help="starvation cap W_max")
    ap.add_argument("--sigma", type=float, default=0.0, help="runtime estimate noise: est = base * lognormal(0, sigma) * bias")
    ap.add_argument("--bias", type=float, default=1.0)
    ap.add_argument("--c-scale", type=float, default=1.0, help="scale every class's communication fraction c")
    ap.add_argument("--experiment", choices=list(EXPERIMENTS) + ["all"])
    ap.add_argument("--outdir", default=os.path.join(HERE, "results"))
    ap.add_argument("--procs", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    argv = sys.argv[1:] if argv is None else argv
    a = ap.parse_args(argv)
    a.argv = argv
    if a.experiment is None and a.policy == "immediate" and a.perf_model == "off":
        legacy_main(a, a.outdir)                     # == the original scorer comparison (regression guard)
        return
    strictness_main(a)


if __name__ == "__main__":
    main()
