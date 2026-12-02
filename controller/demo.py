#!/usr/bin/env python3
"""Live lifecycle scenarios for the controller (plan 09, L1-L7) on the kind cluster.

  python3 -m controller.demo                 all scenarios (L3-L6 three times each) -> results/controller-<time>.md/.json
  python3 -m controller.demo L2 L3           a subset

Each scenario starts the real controller loop (controller.run.Controller) in a background thread with the scenario's
settings, creates pods, waits for the outcome, checks it, and cleans up. Pods run busybox `sh -c "env; sleep N"`.
GPUs are mock devices: a pod's run time does not depend on its placement, so these scenarios test the MECHANISM and
the DECISIONS (gating, claim creation, release, allocation, release on completion), not job completion times.

Blocking state (L3-L7): tier 'root' for "2 GPUs + NIC" needs 2 free GPUs on one root that has a NIC (only n1 :00 and
n2 :00 qualify). Blockers hold 3 of 4 GPUs on n1 :00 (3600 s) and on n2 :00 (2 GPUs 3600 s + 1 GPU `short` s); tier
'node' stays feasible. A blocker is a managed pod whose claim is created FIRST, pinned to exact GPUs by uuid: the
controller sees the claim exists and only releases the pod (its runtime annotation is then known to the policy).
"""
import datetime
import json
import os
import sys
import threading
import time

import topo
from controller import adapter
from controller.kube import Kube
from controller.run import Controller, load_config

HERE = os.path.dirname(os.path.abspath(__file__))
LAB = os.path.dirname(HERE)
GPU_CLASS = "topo-gpu"


class Demo:
    def __init__(self):
        self.base = load_config()
        self.k = Kube.from_config(self.base)
        self.ns = self.base["namespace"]
        self.topo = topo.load_topology()
        self.slices = self.k.items("resourceslices")
        self.uuid, self.root = {}, {}
        for s in self.slices:
            for d in s["spec"].get("devices") or []:
                a = d.get("attributes") or {}
                self.uuid[(s["spec"]["driver"], d["name"])] = a.get("uuid", {}).get("string")
                self.root[(s["spec"]["driver"], d["name"])] = a.get(topo.PCIE, {}).get("string")

    # ------------------------------------------------------------------------------------------- objects
    def pod(self, name, ann, sleep):
        a = {f"topo.lab/{k}": str(v) for k, v in ann.items()}
        self.k.create({"apiVersion": "v1", "kind": "Pod", "metadata": {"name": name, "namespace": self.ns, "annotations": a},
                       "spec": {"restartPolicy": "Never", "terminationGracePeriodSeconds": 0,
                                "containers": [{"name": "c", "image": "busybox:1.36",
                                                "command": ["sh", "-c", f"env; sleep {sleep}"]}]}})

    def blocker(self, name, node, devices, announced, actual):
        drv = self.topo[node].gpu_driver
        uuids = ", ".join(f'"{self.uuid[(drv, d)]}"' for d in devices)
        self.k.create({"apiVersion": "resource.k8s.io/v1", "kind": "ResourceClaim",
                       "metadata": {"name": f"{name}-topo", "namespace": self.ns, "labels": {"topo.lab/blocker": "true"}},
                       "spec": {"devices": {"requests": [{"name": "gpus", "exactly": {
                           "deviceClassName": GPU_CLASS, "count": len(devices),
                           "selectors": [{"cel": {"expression": f'device.driver == "{drv}" && '
                                                                 f'device.attributes["{drv}"].uuid in [{uuids}]'}}]}}]}}})
        self.pod(name, {"class": "generic", "gpus": len(devices), "runtime": announced}, actual)

    def blocking_state(self, short=60, short_actual=None):
        self.blocker("b-n1", "n1", ["gpu-0", "gpu-2", "gpu-4"], 3600, 3600)
        self.blocker("b-n2a", "n2", ["gpu-0", "gpu-1"], 3600, 3600)
        self.blocker("b-n2b", "n2", ["gpu-2"], short, short if short_actual is None else short_actual)
        self.wait_for(lambda: all(self.phase(b) == "Running" for b in ("b-n1", "b-n2a", "b-n2b")), 120, "blockers running")

    def cleanup(self):
        self.k.run("delete", "pods,resourceclaims", "-n", self.ns, "--all", "--wait=true", "--timeout=120s", check=False,
                   timeout=180)

    # ------------------------------------------------------------------------------------------- observation
    def get_pod(self, name):
        r = self.k.run("get", "pod", name, "-n", self.ns, "-o", "json", check=False)
        return json.loads(r.stdout) if r.returncode == 0 else None

    def phase(self, name):
        p = self.get_pod(name)
        return (p or {}).get("status", {}).get("phase")

    def ann(self, name, key):
        p = self.get_pod(name)
        return ((p or {}).get("metadata", {}).get("annotations") or {}).get(f"topo.lab/{key}")

    def claim(self, name):
        r = self.k.run("get", "resourceclaim", f"{name}-topo", "-n", self.ns, "-o", "json", check=False)
        return json.loads(r.stdout) if r.returncode == 0 else None

    def wait_for(self, pred, timeout, what):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if pred():
                return time.time() - t0
            time.sleep(1)
        raise TimeoutError(f"timed out after {timeout}s waiting for {what}")

    def allocation(self, name):
        c = self.claim(name) or {}
        res = ((c.get("status") or {}).get("allocation") or {}).get("devices", {}).get("results", [])
        return [(r["request"], r["device"], self.root.get((r["driver"], r["device"]))) for r in res], res

    def env_ok(self, name, res):
        logs = self.k.run("logs", name, "-n", self.ns, check=False).stdout
        env = dict(l.split("=", 1) for l in logs.splitlines() if "=" in l)
        return topo.env_devices(env) == {r["device"] for r in res}

    # ------------------------------------------------------------------------------------------- run one
    def run(self, sid, fn, **cfg_over):
        cfg = dict(self.base, **cfg_over)
        log = []
        ctl = Controller(self.k, cfg, self.topo, log=lambda m: log.append(f"{time.strftime('%H:%M:%S')} {m}"))
        stop = threading.Event()
        th = threading.Thread(target=ctl.loop, kwargs={"stop": stop}, daemon=True)
        self.cleanup()
        th.start()
        t0 = time.time()
        try:
            rec = fn()
            rec["ok"] = bool(rec.get("ok"))
        except Exception as e:                                   # report, keep going with the next scenario
            rec = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        stop.set()
        th.join(timeout=30)
        rec.update(id=sid, seconds=round(time.time() - t0, 1), controller_log=log[-12:])
        self.cleanup()
        print(f"[{'PASS' if rec['ok'] else 'FAIL'}] {sid} ({rec['seconds']} s): {rec.get('got', rec.get('error'))}", flush=True)
        return rec

    def observe(self, name, t_created):
        p = self.get_pod(name)
        a = p["metadata"].get("annotations") or {}
        alloc, res = self.allocation(name)
        dec, rel = a.get("topo.lab/decided-at"), a.get("topo.lab/released-at")
        return {"decision": a.get("topo.lab/decision"), "allocation": alloc, "roots": sorted({r for _, _, r in alloc}),
                "released_after_s": round(float(rel) - t_created, 1) if rel else None,
                "ewait": a.get("topo.lab/ewait"), "reason": a.get("topo.lab/reason"),
                "env_matches_allocation": self.env_ok(name, res) if p["status"].get("phase") in ("Running", "Succeeded")
                else None, "res": res}


# ================================================================================================ scenarios
JOB = {"class": "io_heavy", "gpus": 2, "nic": "true"}


def l1(d):
    """Gate/claim mechanics on a trivial pod."""
    t = time.time()
    d.pod("l1", {"class": "generic", "gpus": 1, "runtime": 30}, 20)
    p = d.get_pod("l1")
    gated_at_admission = any(g["name"] == d.base["gate"] for g in p["spec"].get("schedulingGates") or [])
    ref = any(r["name"] == "topo" and r.get("resourceClaimName") == "l1-topo" for r in p["spec"].get("resourceClaims", []))
    no_claim_before = d.claim("l1") is None
    d.wait_for(lambda: d.phase("l1") == "Running", 90, "l1 running")
    c = d.claim("l1")
    owner = c["metadata"]["ownerReferences"][0]["uid"] == p["metadata"]["uid"]
    ungated = not d.get_pod("l1")["spec"].get("schedulingGates")
    o = d.observe("l1", t)
    d.wait_for(lambda: d.phase("l1") == "Succeeded", 60, "l1 finished")
    d.wait_for(lambda: d.claim("l1") is None, 30, "claim released after completion")
    checks = {"gated_at_admission": gated_at_admission, "claim_ref": ref, "no_claim_before_decision": no_claim_before,
              "claim_owned_by_pod": owner, "gate_removed": ungated, "env_matches_allocation": o["env_matches_allocation"],
              "claim_released_after_completion": True}
    return {"ok": all(checks.values()), "got": f"checks {checks}", "checks": checks, **o}


def l2(d):
    """Empty cluster: place on root immediately; GPUs and NIC on one root."""
    t = time.time()
    d.pod("l2", dict(JOB, runtime=1200), 30)
    d.wait_for(lambda: d.phase("l2") == "Running", 90, "l2 running")
    o = d.observe("l2", t)
    ok = o["decision"] == "place:root" and len(o["roots"]) == 1 and o["env_matches_allocation"]
    return {"ok": ok, "got": f"{o['decision']} roots {o['roots']} {[x[1] for x in o['allocation']]}", **o}


def l3(d):
    """Blocking state, policy C: waits for the 60 s blocker, then root on n2 :00."""
    d.blocking_state(short=60)
    t = time.time()
    d.pod("l3", dict(JOB, runtime=1200), 30)
    d.wait_for(lambda: d.ann("l3", "decision") == "wait", 60, "a wait decision")
    first = {"decision": "wait", "ewait": d.ann("l3", "ewait"), "reason": d.ann("l3", "reason")}
    d.wait_for(lambda: d.phase("l3") == "Running", 150, "l3 running")
    o = d.observe("l3", t)
    ok = (o["decision"] == "place:root" and o["roots"] == ["pci0000:00"] and o["released_after_s"] >= 30
          and o["env_matches_allocation"])
    return {"ok": ok, "got": f"wait -> {o['decision']} after {o['released_after_s']} s, roots {o['roots']} "
                             f"{[x[1] for x in o['allocation']]}", "first": first, **o}


def l4(d):
    """Blocking state, policy A: tier 'node' immediately."""
    d.blocking_state(short=60)
    t = time.time()
    d.pod("l4", dict(JOB, runtime=1200, policy="immediate"), 30)
    d.wait_for(lambda: d.phase("l4") == "Running", 90, "l4 running")
    o = d.observe("l4", t)
    ok = o["decision"] == "place:node" and o["released_after_s"] < 30 and o["env_matches_allocation"]
    return {"ok": ok, "got": f"{o['decision']} after {o['released_after_s']} s, roots {o['roots']}", **o}


def l5(d):
    """Blocking state, policy C, short job (60 s): falls back at once (waiting does not pay)."""
    d.blocking_state(short=60)
    t = time.time()
    d.pod("l5", dict(JOB, runtime=60), 30)
    d.wait_for(lambda: d.phase("l5") == "Running", 90, "l5 running")
    o = d.observe("l5", t)
    ok = o["decision"] == "place:node" and o["released_after_s"] < 30 and o["env_matches_allocation"]
    return {"ok": ok, "got": f"{o['decision']} after {o['released_after_s']} s", **o}


def l6(d):
    """Blocking state, locality required: waits regardless of runtime, then root; never tier 'node'."""
    d.blocking_state(short=60)
    t = time.time()
    d.pod("l6", dict(JOB, runtime=60, locality="required"), 30)
    d.wait_for(lambda: d.ann("l6", "decision") == "wait", 60, "a wait decision")
    d.wait_for(lambda: d.phase("l6") == "Running", 150, "l6 running")
    o = d.observe("l6", t)
    alts = [a["name"] for a in (d.claim("l6") or {}).get("spec", {}).get("devices", {}).get("requests", [{}])[0]
            .get("firstAvailable", [])]
    ok = o["decision"] == "place:root" and "node" not in alts and o["roots"] == ["pci0000:00"] and o["env_matches_allocation"]
    return {"ok": ok, "got": f"wait -> {o['decision']} after {o['released_after_s']} s; claim alternatives {alts}", **o}


def l7(d):
    """Blocker announces 60 s but runs 3600 s; W_max = 120 s. C waits, then the W_max guard forces tier 'node';
    the reason annotation names the failing stage per node (H2 live)."""
    d.blocking_state(short=60, short_actual=3600)
    t = time.time()
    d.pod("l7", dict(JOB, runtime=5000), 30)
    d.wait_for(lambda: d.ann("l7", "decision") == "wait", 60, "a wait decision")
    reason = d.ann("l7", "reason")
    d.wait_for(lambda: d.phase("l7") == "Running", 200, "l7 running")
    o = d.observe("l7", t)
    ok = o["decision"] == "place:node" and 110 <= (o["released_after_s"] or 0) <= 160 and "constraint" in (reason or "")
    return {"ok": ok, "got": f"wait -> {o['decision']} after {o['released_after_s']} s (W_max 120)", "wait_reason": reason, **o}


SCENARIOS = {"L1": (l1, {}, 1), "L2": (l2, {}, 1), "L3": (l3, {}, 3), "L4": (l4, {}, 3), "L5": (l5, {}, 3),
             "L6": (l6, {}, 3), "L7": (l7, {"wmax": 120}, 1)}


def main(argv=None):
    ids = (argv if argv is not None else sys.argv[1:]) or list(SCENARIOS)
    d = Demo()
    out = []
    for sid in ids:
        fn, over, reps = SCENARIOS[sid]
        for i in range(reps):
            out.append(d.run(f"{sid}#{i + 1}" if reps > 1 else sid, lambda fn=fn: fn(d), **over))
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    base = os.path.join(LAB, "results", f"controller-{stamp}")
    for r in out:
        r.pop("res", None)
    json.dump(out, open(base + ".json", "w"), indent=1, default=str)
    with open(base + ".md", "w") as f:
        f.write("| scenario | result | seconds | outcome |\n|---|---|---|---|\n")
        for r in out:
            f.write(f"| {r['id']} | {'PASS' if r['ok'] else 'FAIL'} | {r['seconds']} | {r.get('got', r.get('error'))} |\n")
        f.write("\nDetails per scenario (decision, allocation, E[wait] annotation, reason annotation):\n")
        for r in out:
            f.write(f"\n**{r['id']}**\n- decision: {r.get('decision')}\n- allocation: {r.get('allocation')}\n"
                    f"- released after: {r.get('released_after_s')} s\n- ewait: {r.get('ewait')}\n"
                    f"- reason: {(r.get('wait_reason') or (r.get('first') or {}).get('reason') or r.get('reason'))}\n")
    print(f"\n{sum(r['ok'] for r in out)}/{len(out)} passed -> results/controller-{stamp}.md and .json")


if __name__ == "__main__":
    main()
