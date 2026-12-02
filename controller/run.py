#!/usr/bin/env python3
"""Topology-aware placement controller: takes opted-in pods through every lifecycle phase (see controller/__init__).

  python3 -m controller.run --install          create the namespace and the admission policies (once)
  python3 -m controller.run                    run the loop (Ctrl-C to stop)
  python3 -m controller.run --once             one reconcile pass (debugging / tests)
  python3 -m controller.run --uninstall        remove the admission policies (namespace kept)

Decisions call the same code as the simulator: strictness POLICIES[...].decide (default C = completion_q),
scoring frag_aware (placement inside the tier), scoring.enforce.scored_claim (pinned claim), claimgen (ladder),
explain (reasons for infeasible tiers).
"""
import argparse
import contextlib
import json
import os
import time

import yaml

import claimgen
import explain
import topo
from scoring import enforce, frag_aware
from scoring.inventory import PERF_MODEL_COST, Inventory, cost_overrides
from strictness import POLICIES, Cfg, estimate, is_place
from strictness.common import tier_task

from . import adapter, mutate
from .kube import Kube, KubeError
from .mutate import ANN

HERE = os.path.dirname(os.path.abspath(__file__))
MANAGED_BY = {"app.kubernetes.io/managed-by": "topo-placement-controller"}


def load_config(path=None):
    return yaml.safe_load(open(path or os.path.join(HERE, "config.yaml")))


class Controller:
    def __init__(self, kube, cfg, topo_nodes=None, clock=time.time, log=print):
        self.kube, self.cfg, self.clock, self.log = kube, cfg, clock, log
        self.topo = topo_nodes or topo.load_topology()
        self.inv0 = Inventory.from_topology(self.topo)          # empty cluster: tier ladders, reference qualities
        self.history = estimate.History()
        self.timers = {}                                         # pod name -> wake-up time from a Wait decision
        self.last_decision = {}                                  # pod name -> text (avoid repeating Events)
        self.recorded = set()                                    # finished pods already counted in the history
        self.timings = []                                        # per decision: phase durations (latency measurement)

    # ---------------------------------------------------------------------------------------- snapshot
    def snapshot(self):
        k, ns = self.kube, self.cfg["namespace"]
        rules = k.run("get", "devicetaintrules", "-o", "json", check=False).stdout
        return {"pods": k.items("pods", "-n", ns), "claims": k.items("resourceclaims", "-A"),
                "slices": k.items("resourceslices"), "classes": k.items("deviceclasses"),
                "rules": json.loads(rules)["items"] if rules.strip() else [], "now": self.clock()}

    # ---------------------------------------------------------------------------------------- one pass
    def reconcile(self, snap=None):
        """One pass over every phase. -> dict summary (for logs and tests).
        Timing (wall clock, perf_counter; no effect on decisions): every decision on a gated pod appends to
        self.timings {pod, policy, decision, snapshot_ms, decide_ms, reasons_ms, [claim_build_ms, create_ms,
        ungate_ms, alloc_s]}; snapshot_ms is the API read of this pass (None when the caller passed a snapshot)."""
        t_snap = time.perf_counter()
        snap_ms = None
        if snap is None:
            snap = self.snapshot()
            snap_ms = 1000 * (time.perf_counter() - t_snap)
        cfg, now = self.cfg, snap["now"]
        pods = [p for p in snap["pods"] if adapter.managed(p, cfg)]
        summary = {"released": [], "waiting": [], "placed": None, "errors": []}

        # DONE: finished pods -> history + delete their claim (frees the devices for waiting pods)
        freed = set()
        for p in pods:
            if p.get("status", {}).get("phase") in ("Succeeded", "Failed"):
                freed |= self._finish(p, snap, summary)
        if freed:   # decide on the state AFTER the release: the deleted claims' devices are free in this very pass
            snap = dict(snap, claims=[c for c in snap["claims"]
                                      if (c["metadata"].get("namespace"), c["metadata"]["name"]) not in freed])

        ctx = cost_overrides(PERF_MODEL_COST) if cfg.get("perf_model", True) else contextlib.nullcontext()
        with ctx:
            inv = adapter.scoring_inventory(snap, self.topo)
            running, ests = self._running(pods, snap, inv, now)
            gated = sorted((p for p in pods if adapter.gated(p, cfg)),
                           key=lambda p: (p["metadata"]["creationTimestamp"], p["metadata"]["name"]))
            ahead = []
            for p in gated:
                name = p["metadata"]["name"]
                try:
                    task = adapter.task_of(p, cfg)
                except ValueError as e:
                    self._note(p, {ANN["decision"]: "error", ANN["reason"]: str(e)}, "TopoInvalid", str(e), "Warning")
                    summary["errors"].append((name, str(e)))
                    continue
                if adapter.claim_of(p, snap, cfg):            # claim already created (e.g. restart after a crash)
                    self._ungate(p)
                    summary["released"].append(name)
                    continue
                est, src = adapter.estimate_of(p, task, cfg, self.history)
                tm = {"pod": name, "policy": task.get("policy"), "snapshot_ms": snap_ms, "decide_ms": 0.0,
                      "reasons_ms": 0.0}
                if task["class"] not in adapter.WHOLE_GPU_CLASSES:          # inference: no strictness tiers
                    d, job, why = "place", None, {}
                else:
                    job = adapter.job_of(p, task, est, self.inv0)
                    pol = POLICIES[task["policy"]]
                    t1 = time.perf_counter()
                    dec = pol.decide(job, now, inv, running, Cfg(wmax=float(cfg["wmax"])), list(ahead))
                    tm["decide_ms"] = 1000 * (time.perf_counter() - t1)
                    d = dec if is_place(dec) else dec
                    t1 = time.perf_counter()
                    why = self._reasons(task, job, snap)
                    ew = self._ewait(pol, job, now, inv, running, ahead)
                    tm["reasons_ms"] = 1000 * (time.perf_counter() - t1)
                self.timings.append(tm)
                if job is not None and not is_place(d):
                    tm["decision"] = "wait"
                    text = f"wait (policy {task['policy']}; est {est:.0f}s from {src})"
                    self._note(p, {ANN["decision"]: "wait", ANN["reason"]: self._fmt_reasons(why),
                                   ANN["ewait"]: ew, ANN["decided-at"]: f"{now:.0f}"},
                               "TopoWait", f"{text}: {self._fmt_reasons(why)} | {ew}")
                    if d.until is not None:
                        self.timers[name] = d.until
                    summary["waiting"].append(name)
                    ahead.append(job)
                    continue
                tier = d.tier if job is not None else 0
                tm["decision"] = f"place:{job['tiers'][tier] if job is not None else 'generator'}"
                tm.update(self._place(p, task, job, tier, inv, snap, now, est, src, why, ew if job is not None else ""))
                summary["placed"] = (name, job["tiers"][tier] if job is not None else "generator")
                break                                          # one placement per pass (serialised), then re-snapshot
        return summary

    # ---------------------------------------------------------------------------------------- phases
    def _running(self, pods, snap, inv, now):
        """[(estimated end, Placement)] of released, allocated, unfinished pods (E[wait] input)."""
        out, ests = [], {}
        for p in pods:
            if adapter.gated(p, self.cfg) or p.get("status", {}).get("phase") in ("Succeeded", "Failed"):
                continue
            c = adapter.claim_of(p, snap, self.cfg)
            pl = adapter.placement_of(c, inv, self.topo) if c else None
            start = adapter.start_of(p)
            if pl is None or start is None:
                continue
            try:
                task = adapter.task_of(p, self.cfg)
            except ValueError:
                continue
            est, _ = adapter.estimate_of(p, task, self.cfg, self.history)
            ests[p["metadata"]["name"]] = est
            out.append((now + estimate.remaining(est, now - start)[0], pl))
        return out, ests

    def _reasons(self, task, job, snap):
        """explain.py's reason for every tier that is infeasible now (H2 live). -> {tier: text}."""
        inv = adapter.explain_inventory(snap, self.topo)
        caps = adapter.caps(snap)
        out = {}
        for tier in job["tiers"]:
            t = dict(task, locality="required") if tier == "root" else dict(task, **{"class": "generic"}, locality="preferred")
            t = {k: v for k, v in t.items() if k in ("name", "class", "gpus", "needs_nic", "locality")}
            dev, _ = claimgen.compile_task(t, caps)
            claim = {"metadata": {"name": f"{task['name']}-{tier}"}, "spec": {"devices": dev}}
            rep = explain.explain(claim, inv)
            if rep["feasible"]:
                out[tier] = "feasible now"
            else:
                bad = [f"{n} {r['stage']}: {r['reason']}" for n, r in rep["nodes"].items()
                       if not r["feasible"] and r["stage"] not in ("class_cel",)]
                out[tier] = "; ".join(bad[:4])
        return out

    @staticmethod
    def _fmt_reasons(why):
        return " | ".join(f"{t}: {r}" for t, r in why.items())

    @staticmethod
    def _ewait(pol, job, now, inv, running, ahead):
        """The quantities the completion policies compare: E[wait] and expected completion per tier."""
        parts = []
        for k, tier in enumerate(job["tiers"]):
            if pol.NAME == "completion_q":
                e, at = pol.expected_wait(inv, job, k, now, running, 1e12, list(ahead), frag_aware.LAMBDA)
            else:
                e, at = pol.expected_wait(inv, job, k, now, running, 1e12)
            if at is None:
                parts.append(f"{tier}: not within horizon")
                continue
            done = e + job["est"] * pol.factor(job["c"], pol.tier_quality(at, job, k, frag_aware.LAMBDA))
            parts.append(f"{tier}: E[wait] {e:.0f}s, completion {done:.0f}s")
        return "; ".join(parts)

    def _place(self, pod, task, job, k, inv, snap, now, est, src, why, ew):
        """Build and create the claim, ungate, wait for the allocation. -> phase durations (see reconcile)."""
        cfg, meta = self.cfg, pod["metadata"]
        t1 = time.perf_counter()
        caps = adapter.caps(snap)
        gen_task = {x: task[x] for x in ("name", "class", "gpus", "needs_nic", "locality", "gpu_memory_gi") if x in task}
        if job is None:
            dev, rep = claimgen.compile_task(gen_task, caps)
            tier = "generator"
        else:
            ranked = frag_aware.rank(inv, tier_task(job, k), None)
            dev, rep = enforce.scored_claim(gen_task, ranked, caps, int(cfg["pins"]))
            dev = self._from_tier(dev, job["tiers"][k])
            tier = job["tiers"][k]
        claim = {"apiVersion": "resource.k8s.io/v1", "kind": "ResourceClaim",
                 "metadata": {"name": mutate.claim_name(pod, cfg), "namespace": meta["namespace"], "labels": dict(MANAGED_BY),
                              "ownerReferences": [{"apiVersion": "v1", "kind": "Pod", "name": meta["name"],
                                                   "uid": meta["uid"]}],
                              "annotations": {"topo.lab/report": json.dumps(rep, sort_keys=True)[:4000]}},
                 "spec": {"devices": dev}}
        tm = {"claim_build_ms": 1000 * (time.perf_counter() - t1)}
        t1 = time.perf_counter()
        self.kube.create(claim)
        tm["create_ms"] = 1000 * (time.perf_counter() - t1)
        self._note(pod, {ANN["decision"]: f"place:{tier}", ANN["tier"]: tier, ANN["reason"]: self._fmt_reasons(why),
                         ANN["ewait"]: ew, ANN["decided-at"]: f"{now:.0f}"},
                   "TopoPlace", f"place on tier {tier} (policy {task['policy']}; est {est:.0f}s from {src}); "
                                f"claim {claim['metadata']['name']} alternatives {rep.get('alternatives')}")
        t1 = time.perf_counter()
        self._ungate(pod)
        tm["ungate_ms"] = 1000 * (time.perf_counter() - t1)
        self.timers.pop(meta["name"], None)
        t1 = time.perf_counter()
        al = self._await_allocation(pod, claim["metadata"]["name"])
        tm["alloc_s"] = (time.perf_counter() - t1) if al else None
        return tm

    @staticmethod
    def _from_tier(dev, tier):
        """Keep the pinned picks and the generator ladder from the decided tier down (drop better tiers' steps)."""
        order = ["nvlink", "root", "node"]
        drop = set(order[:order.index(tier)]) if tier in order else set()
        req = dev["requests"][0]
        if "firstAvailable" not in req or not drop:
            return dev
        alts = [a for a in req["firstAvailable"] if a["name"] not in drop]
        cons = [c for c in dev.get("constraints", []) if not any(r.split("/")[-1] in drop for r in c["requests"])]
        out = dict(dev, requests=[dict(req, firstAvailable=alts)] + dev["requests"][1:])
        if cons:
            out["constraints"] = cons
        else:
            out.pop("constraints", None)
        return out

    def _ungate(self, pod):
        meta = pod["metadata"]
        gates = pod["spec"].get("schedulingGates") or []
        keep = [g for g in gates if g["name"] != self.cfg["gate"]]
        self.kube.patch_json("pod", meta["name"], meta["namespace"],
                             [{"op": "test", "path": "/spec/schedulingGates", "value": gates},
                              {"op": "replace", "path": "/spec/schedulingGates", "value": keep}])
        self.kube.annotate("pod", meta["name"], meta["namespace"], {ANN["released-at"]: f"{self.clock():.0f}"})

    def _await_allocation(self, pod, claim):
        ns, t0 = pod["metadata"]["namespace"], self.clock()
        while self.clock() - t0 < float(self.cfg["alloc_timeout"]):
            try:
                c = self.kube.json("get", "resourceclaim", claim, "-n", ns)
            except KubeError:
                c = {}
            al = (c.get("status") or {}).get("allocation")
            if al:
                devs = ", ".join(r["device"] for r in al["devices"]["results"])
                self.log(f"  {claim}: allocated {devs}")
                return al
            time.sleep(float(self.cfg.get("alloc_poll", 1.0)))
        self.log(f"  {claim}: not allocated within {self.cfg['alloc_timeout']}s (left to the scheduler)")
        return None

    def _finish(self, pod, snap, summary):
        """-> {(namespace, claim name)} of the claim released here (empty if none)."""
        meta = pod["metadata"]
        c = adapter.claim_of(pod, snap, self.cfg)
        if meta["uid"] not in self.recorded:
            st = next((cs.get("state", {}).get("terminated") for cs in pod.get("status", {}).get("containerStatuses", [])
                       if cs.get("state", {}).get("terminated")), None)
            if st and st.get("startedAt") and st.get("finishedAt"):
                task = adapter.task_of(pod, self.cfg)
                key = estimate.history_key(meta["namespace"], None, pod["spec"]["containers"][0].get("image"), task["gpus"])
                self.history.record(key, adapter.ts(st["finishedAt"]) - adapter.ts(st["startedAt"]))
            self.recorded.add(meta["uid"])
        if c is not None:
            self.kube.delete("resourceclaim", c["metadata"]["name"], meta["namespace"])
            self._note(pod, {ANN["decision"]: "done"}, "TopoDone", f"finished; claim {c['metadata']['name']} released")
            summary["released"].append(meta["name"])
            return {(meta["namespace"], c["metadata"]["name"])}
        return set()

    def _note(self, pod, annotations, reason, message, kind="Normal"):
        meta = pod["metadata"]
        self.kube.annotate("pod", meta["name"], meta["namespace"], annotations)
        if self.last_decision.get(meta["name"]) != message:
            self.kube.event(pod, reason, message, kind)
            self.last_decision[meta["name"]] = message
        self.log(f"  {meta['name']}: {message}")

    # ---------------------------------------------------------------------------------------- loop
    def next_wake(self, now):
        return min([now + float(self.cfg["resync"])] + [t for t in self.timers.values() if t > now])

    def loop(self, once=False, stop=None):
        """Reconcile until Ctrl-C (or until the threading.Event `stop` is set)."""
        while not (stop is not None and stop.is_set()):
            t = self.clock()
            try:
                s = self.reconcile()
                if s["placed"] or s["waiting"] or s["released"] or s["errors"]:
                    self.log(f"[{time.strftime('%H:%M:%S')}] placed={s['placed']} waiting={s['waiting']} "
                             f"released={s['released']} errors={len(s['errors'])}")
            except KubeError as e:
                self.log(f"[{time.strftime('%H:%M:%S')}] kubectl error: {e}")
            if once:
                return
            pause = max(0.5, self.next_wake(t) - self.clock())
            if stop is not None:
                stop.wait(pause)
            else:
                time.sleep(pause)


def install(kube, cfg):
    kube.apply([{"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": cfg["namespace"]}}] + mutate.policies(cfg))


def uninstall(kube):
    for kind, name in (("mutatingadmissionpolicybinding", "topo-placement"), ("mutatingadmissionpolicy", "topo-placement"),
                       ("validatingadmissionpolicybinding", "topo-placement-named"),
                       ("validatingadmissionpolicy", "topo-placement-named")):
        kube.run("delete", kind, name, "--ignore-not-found", check=False)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=os.path.join(HERE, "config.yaml"))
    ap.add_argument("--install", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--once", action="store_true")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    kube = Kube.from_config(cfg)
    if a.install:
        install(kube, cfg)
        print(f"installed: namespace {cfg['namespace']}, MutatingAdmissionPolicy topo-placement, "
              f"ValidatingAdmissionPolicy topo-placement-named")
        return
    if a.uninstall:
        uninstall(kube)
        print("admission policies removed")
        return
    Controller(kube, cfg).loop(once=a.once)


if __name__ == "__main__":
    main()
