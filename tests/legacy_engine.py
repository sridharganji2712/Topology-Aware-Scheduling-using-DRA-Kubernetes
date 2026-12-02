"""Frozen copy of simulate.run_policy as it was before plan 11 P2 (2026-11-29), kept ONLY as a test fixture: the
steppable engine (simulate.run_policy_steps) must give per-seed results identical to it for every existing arm.
Do not edit; it is the reference."""
import heapq
import math
import statistics

from scoring.inventory import capacity, quality
from simulate import remaining_estimate, subgroup_stats
from strictness import factor, is_place
from strictness.common import EPS, best, feasible_tiers


def run_policy(decide, tasks, inv0, seed, cfg):
    inv = inv0.copy()
    queue, deps, timers, recs, caps = [], [], [], {}, []
    pending, running, vol = {}, {}, {}
    i, now, end, wakeups = 0, 0.0, 0.0, 0

    def schedule(now):
        for t in list(queue):
            snap = [(now + remaining_estimate(r["t"]["est"], now - r["start"]), r["p"]) for r in running.values()]
            d = decide(t, now, inv, snap, cfg, queue[:queue.index(t)])   # jobs ahead: used only by D+
            v = vol.setdefault(t["id"], [0.0, None])  # voluntary wait: waiting although some tier was feasible
            if v[1] is not None:
                v[0] += now - v[1]
                v[1] = None
            if is_place(d):                           # a Place from any (self-contained) policy file
                p = best(inv, t, d.tier, cfg.lam)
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
            now = na
            caps.append(capacity(inv))
            queue.append(tasks[i])
            i += 1
        elif nd <= nt:
            now, jid, p = heapq.heappop(deps)
            end = now
            inv.release(p)
            running.pop(jid)
        else:
            now, jid = heapq.heappop(timers)
            if pending.get(jid) != now:
                continue                              # superseded by an earlier timer
            del pending[jid]
            if not any(t["id"] == jid for t in queue):
                continue                              # already placed
            wakeups += 1
        schedule(now)
    placed = list(recs.values())
    multi = [r for r in placed if r["t"]["gpus"] > 1]
    nic = [r for r in placed if r["t"]["needs_nic"]]
    strict = [r for r in placed if r["t"]["locality"] == "required"]
    ladder = [r for r in placed if len(r["t"]["tiers"]) > 1]
    fb = [r for r in ladder if r["tier"] > 0]
    waits = sorted(r["wait"] for r in placed)
    jct = sorted(r["wait"] + r["actual"] for r in placed)
    pick = lambda xs: xs[int(0.95 * (len(xs) - 1))] if xs else 0
    return {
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
    }
