#!/usr/bin/env python3
"""Live scheduling latency of the controller on the kind cluster (2026-11-29).

  python3 -m controller.latency_live            -> results/latency-live-<stamp>.md/.json

Phases timed by the controller itself (controller/run.py, Controller.timings, perf_counter wall clock):
  snapshot_ms     API reads of one pass (pods, claims, ResourceSlices, DeviceClasses, taint rules)
  decide_ms       the strictness policy's decide()                                   (pure computation)
  reasons_ms      feasibility reasons (explain.py) + E[wait] text for the annotations  (pure computation)
  claim_build_ms  frag_aware ranking + pinned claim (enforce.scored_claim) + tier trim (pure computation)
  create_ms       API write of the ResourceClaim
  ungate_ms       API patch that removes the scheduling gate (+ the released-at annotation)
  alloc_s         gate removed -> claim allocated (scheduler + DRA allocator), polled every 0.1 s
Runs: (1) 10 sequential placements on the empty cluster with policy C (ours) and 10 with policy A; (2) policy C's WAIT
decisions under the L3 blocking state with 3 queued jobs (the queue replay); (3) the cost of one plain kubectl call
through this lab's docker-exec transport, which every API phase above includes.
Pods are mock-GPU busybox pods (controller/demo.py helpers), cleaned up afterwards.
"""
import datetime
import json
import os
import statistics
import threading
import time

from controller.demo import Demo
from controller.run import Controller

HERE = os.path.dirname(os.path.abspath(__file__))
LAB = os.path.dirname(HERE)
JOBS = [{"class": "io_heavy", "gpus": 2, "nic": "true"}, {"class": "training", "gpus": 4},
        {"class": "generic", "gpus": 1}]
PHASES = ["snapshot_ms", "decide_ms", "reasons_ms", "claim_build_ms", "create_ms", "ungate_ms", "alloc_s"]


def start(d, **over):
    cfg = dict(d.base, alloc_poll=0.1, resync=1, **over)
    ctl = Controller(d.k, cfg, d.topo, log=lambda m: None)
    stop = threading.Event()
    th = threading.Thread(target=ctl.loop, kwargs={"stop": stop}, daemon=True)
    th.start()
    return ctl, stop, th


def placements(d, policy, n):
    d.cleanup()
    ctl, stop, th = start(d, policy=policy)
    try:
        for i in range(n):
            name = f"lat-{policy[:4]}-{i}"
            d.pod(name, dict(JOBS[i % len(JOBS)], runtime=30), 2)
            d.wait_for(lambda: d.phase(name) == "Succeeded", 120, f"{name} finished")
            d.wait_for(lambda: d.claim(name) is None, 60, f"{name} claim released")
    finally:
        stop.set()
        th.join(timeout=60)
        d.cleanup()
    return [t for t in ctl.timings if str(t.get("decision", "")).startswith("place")]


def waits(d, seconds=30):
    d.cleanup()
    ctl, stop, th = start(d, policy="completion_q")       # first: the controller is what releases the blocker pods
    try:
        d.blocking_state(short=60)
        for i in range(3):
            d.pod(f"lat-wait-{i}", dict(JOBS[0], runtime=1200), 30)
        time.sleep(seconds)
    finally:
        stop.set()
        th.join(timeout=60)
        d.cleanup()
    return [t for t in ctl.timings if t.get("decision") == "wait"]


def kubectl_cost(d, n=10):
    out = []
    for _ in range(n):
        t = time.perf_counter()
        d.k.run("get", "pods", "-n", d.ns, "-o", "name", check=False)
        out.append(1000 * (time.perf_counter() - t))
    return out


def stats(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    return {"n": len(xs), "median": statistics.median(xs), "p95": xs[int(0.95 * (len(xs) - 1))], "max": xs[-1]}


def main():
    t0 = time.time()
    d = Demo()
    res = {"C_place": placements(d, "completion_q", 10), "A_place": placements(d, "immediate", 10),
           "C_wait": waits(d), "kubectl_ms": kubectl_cost(d)}
    summ = {}
    for key in ("C_place", "A_place", "C_wait"):
        summ[key] = {ph: stats([(t.get(ph) * 1000 if ph == "alloc_s" and t.get(ph) is not None else t.get(ph))
                                for t in res[key]]) for ph in PHASES}
    summ["kubectl_ms"] = stats(res["kubectl_ms"])
    lbl = {"C_place": "C (ours), placements", "A_place": "A, placements", "C_wait": "C (ours), wait decisions"}
    md = [f"# Live scheduling latency (controller on the kind cluster)\n\n{datetime.datetime.now():%Y-%m-%d %H:%M}. "
          "Wall clock (perf_counter) inside the controller; median / p95 in ms (n = decisions). Computation phases are "
          "the decision step proper; API phases include this lab's docker-exec kubectl transport (one plain kubectl "
          f"call: median {summ['kubectl_ms']['median']:.0f} ms, p95 {summ['kubectl_ms']['p95']:.0f} ms).\n\n"
          "| run | n | snapshot (API) | decide | reasons | claim build | create (API) | ungate (API) | "
          "gate removed → allocated |\n|---|---|---|---|---|---|---|---|---|\n"]
    for key in ("C_place", "A_place", "C_wait"):
        s = summ[key]
        cell = lambda ph: "—" if s[ph] is None else f"{s[ph]['median']:.1f} / {s[ph]['p95']:.1f}"
        md.append(f"| {lbl[key]} | {len(res[key])} | " + " | ".join(cell(ph) for ph in PHASES) + " |\n")
    comp = lambda t: (t.get("decide_ms") or 0) + (t.get("reasons_ms") or 0) + (t.get("claim_build_ms") or 0)
    for key in ("C_place", "A_place"):
        s = stats([comp(t) for t in res[key]])
        md.append(f"\n{lbl[key]}: decision step (decide + reasons + claim build) median {s['median']:.1f} ms, "
                  f"p95 {s['p95']:.1f} ms.")
    md.append(f"\n\nCommand: `python3 -m controller.latency_live` ({time.time() - t0:.0f} s)\n")
    os.makedirs(os.path.join(LAB, "results"), exist_ok=True)
    base = os.path.join(LAB, "results", f"latency-live-{datetime.datetime.now():%Y%m%d-%H%M%S}")
    open(base + ".md", "w").write("".join(md))
    json.dump({"summary": summ, "raw": res}, open(base + ".json", "w"), indent=1, default=str)
    print("".join(md))
    print(f"saved {os.path.relpath(base, LAB)}.md and .json")


if __name__ == "__main__":
    main()
