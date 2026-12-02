#!/usr/bin/env python3
"""Record decision states for the cleanup's policy-equivalence test (cleanup plan P0 -> used in P4).

  .venv/bin/python tests/record_decision_states.py      -> tests/data/decision_states.json.gz

Each kept policy plays check seeds (500000+, never the evaluation seeds) at the three evaluation loads with the perf
model on. States are recorded with quotas per kind, because most calls are "nothing fits, wait" (where every policy
agrees): up to QUOTA["place"] placements, QUOTA["wait_feasible"] voluntary waits (some tier fits but the policy waits:
where policies differ) and QUOTA["wait_blocked"] waits with nothing feasible. Every 3rd call of a kind is taken, to
spread the sample over the episodes. Saved: the full input (job, now, used GPUs, running jobs with their placements,
jobs ahead, cfg) and the decision. Floats survive JSON exactly (repr round-trip).
"""
import gzip
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import simulate                                                         # noqa: E402
from scoring.inventory import PERF_MODEL_COST, cost_overrides           # noqa: E402
from strictness import POLICIES, Cfg                                    # noqa: E402

QUOTA = {"place": 400, "wait_feasible": 400, "wait_blocked": 200}
N = sum(QUOTA.values())
MAX_SEEDS = 400                                          # stop even if a quota cannot be filled
LOADS = {"medium": 7.0, "high": 4.0, "very high": 3.0}
KEPT = ["immediate", "completion", "completion_q", "completion_q_cap", "always_wait"]


def pl(p):
    return {"node": p.node, "gpus": [g.name for g in p.gpus], "nic": p.nic.name if p.nic else None}


def dec(d):
    return {"type": type(d).__name__, "tier": getattr(d, "tier", None), "until": getattr(d, "until", None)}


def record(pol):
    from strictness.common import feasible_tiers
    states, calls, have = [], {k: 0 for k in QUOTA}, {k: 0 for k in QUOTA}
    base = POLICIES[pol].decide

    def spy(job, now, inv, running, cfg, ahead=()):
        d = base(job, now, inv, running, cfg, ahead)
        kind = "place" if type(d).__name__ == "Place" else "wait_feasible" if feasible_tiers(inv, job) else "wait_blocked"
        calls[kind] += 1
        if calls[kind] % 3 == 0 and have[kind] < QUOTA[kind]:
            have[kind] += 1
            states.append({"kind": kind, "job": job, "now": now, "used": sorted(map(list, inv.used)),
                           "running": [[end, pl(p)] for end, p in running], "ahead": list(ahead),
                           "cfg": {"wmax": cfg.wmax, "lam": cfg.lam, "cap_k": cfg.cap_k}, "decision": dec(d)})
        return d
    inv0 = simulate._inv0()
    seed = 500000
    while len(states) < N and seed < 500000 + MAX_SEEDS:
        for load, inter in LOADS.items():
            tasks = simulate.enrich(simulate.workload(60, inter, random.Random(seed), inv0), seed, inv0, True)
            simulate.run_policy(spy, tasks, inv0, seed, Cfg())
        seed += 1
    return states


def main():
    out = {"perf_model": True, "policies": {}}
    with cost_overrides(PERF_MODEL_COST):
        for pol in KEPT:
            out["policies"][pol] = record(pol)
            kinds = {}
            for s in out["policies"][pol]:
                kinds[s["kind"]] = kinds.get(s["kind"], 0) + 1
            print(f"{pol:18s} {len(out['policies'][pol])} states {kinds}", flush=True)
    os.makedirs(os.path.join(HERE, "data"), exist_ok=True)
    path = os.path.join(HERE, "data", "decision_states.json.gz")
    with gzip.open(path, "wt") as f:
        json.dump(out, f)
    print(f"saved {path} ({os.path.getsize(path) / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
