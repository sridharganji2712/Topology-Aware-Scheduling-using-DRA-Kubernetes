"""Phase 5 controller, offline: admission mutation, adapter, and full lifecycles against an in-memory fake cluster
whose 'scheduler' allocates claims with explain.allocate (first fit in device order, like DRA).

Scenarios follow plan 09 (L2-L6), with the blocking state: 3 of 4 GPUs held on n1 :00 and on n2 :00 (one n2 blocker
runs 60 s, the others 3600 s), so tier 'root' for 2 GPUs + NIC is busy and tier 'node' is free (n1 :80).
"""
import copy
import datetime
import json

import pytest

import explain
import topo
from controller import adapter, mutate
from controller.run import Controller
from scoring.inventory import Inventory

CFG = {"namespace": "topo-demo", "gate": "topo.lab/placement", "claim_suffix": "-topo", "policy": "completion_q",
       "wmax": 1800, "pins": 3, "resync": 5, "alloc_timeout": 5, "perf_model": True,
       "runtime_defaults": {"training": 1800, "io_heavy": 1200, "inference": 600, "generic": 900}}
T0 = 1_800_000_000.0
TOPO = topo.load_topology()


def iso(t):
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def slices_with_uuids():
    out = copy.deepcopy(explain.offline_slices(TOPO))
    for s in out:
        for d in s["spec"].get("devices") or []:
            d["attributes"]["uuid"] = {"string": f"u-{s['spec']['driver']}-{d['name']}"}
    return out


class FakeKube:
    """In-memory API: pods (admitted through mutate.mutate), claims, slices, classes; a first-fit 'scheduler'."""

    def __init__(self, clock):
        self.clock = clock
        self.pods, self.claims, self.events = {}, {}, []
        self.slices, self.classes = slices_with_uuids(), topo.device_classes(TOPO)

    # --- the subset of controller.kube.Kube the controller uses
    def items(self, kind, *args):
        if kind == "pods":
            return [copy.deepcopy(p) for p in self.pods.values()]
        if kind == "resourceclaims":
            return [copy.deepcopy(c) for c in self.claims.values()]
        if kind == "resourceslices":
            return copy.deepcopy(self.slices)
        if kind == "deviceclasses":
            return copy.deepcopy(self.classes)
        raise KeyError(kind)

    def run(self, *args, check=True, **kw):
        class R:
            stdout = json.dumps({"items": []})
        return R()

    def json(self, verb, kind, name, *args):
        return copy.deepcopy(self.claims.get(name, {}))

    def create(self, obj):
        assert obj["kind"] == "ResourceClaim"
        self.claims[obj["metadata"]["name"]] = copy.deepcopy(obj)

    def delete(self, kind, name, namespace, wait=False):
        self.claims.pop(name, None)

    def patch_json(self, kind, name, namespace, ops):
        p = self.pods[name]
        for op in ops:
            if op["op"] == "test":
                assert p["spec"].get("schedulingGates") == op["value"]
            elif op["op"] == "replace":
                p["spec"]["schedulingGates"] = op["value"]
        self.schedule()

    def annotate(self, kind, name, namespace, annotations):
        self.pods[name]["metadata"].setdefault("annotations", {}).update(annotations)

    def event(self, pod, reason, message, kind="Normal"):
        self.events.append((pod["metadata"]["name"], reason, message))

    # --- test helpers
    def submit(self, name, created, **ann):
        pod = {"apiVersion": "v1", "kind": "Pod",
               "metadata": {"name": name, "namespace": "topo-demo", "uid": f"uid-{name}", "creationTimestamp": iso(created),
                            "annotations": {f"topo.lab/{k.replace('_', '-')}": str(v) for k, v in ann.items()}},
               "spec": {"containers": [{"name": "c", "image": "busybox:1.36"}]}, "status": {"phase": "Pending"}}
        self.pods[name] = mutate.mutate(pod, CFG)              # admission

    def hold(self, name, node, devices, runtime, started, actual=None):
        """A blocker: a managed, already-running pod whose claim holds the given GPUs."""
        ann = {"class": "generic", "gpus": len(devices), "runtime": runtime}
        if actual is not None:
            ann["actual_runtime"] = actual
        self.submit(name, started - 1, **ann)
        p = self.pods[name]
        p["spec"]["schedulingGates"] = []
        p["status"] = {"phase": "Running", "startTime": iso(started)}
        drv = TOPO[node].gpu_driver
        self.claims[f"{name}-topo"] = {"metadata": {"name": f"{name}-topo", "namespace": "topo-demo"},
                                       "status": {"allocation": {"devices": {"results": [
                                           {"request": "gpus", "driver": drv, "pool": node, "device": d} for d in devices]}}}}

    def snap(self):
        return {"pods": self.items("pods"), "claims": self.items("resourceclaims"), "slices": self.items("resourceslices"),
                "classes": self.items("deviceclasses"), "rules": [], "now": self.clock()}

    def schedule(self):
        """Allocate every released pod whose claim exists and is unallocated, and start the pod. Like the real
        scheduler: per node, the first feasible firstAvailable alternative in device order (explain = first fit);
        across nodes, the node whose alternative comes earliest is preferred (DRA score 8 - position), first on a tie."""
        for p in self.pods.values():
            if p["spec"].get("schedulingGates") or p["status"].get("phase") != "Pending":
                continue
            c = self.claims.get(p["metadata"]["name"] + "-topo")
            if not c or (c.get("status") or {}).get("allocation"):
                continue
            rep = explain.explain(c, adapter.explain_inventory(self.snap(), TOPO))
            feas = [(n, r) for n, r in rep["nodes"].items() if r["feasible"]]
            if not feas:
                continue
            order = [a["alternative"] for a in rep.get("alternatives") or []]
            node, r = min(feas, key=lambda nr: order.index(nr[1]["alternative"]) if nr[1].get("alternative") in order else 0)
            c["status"] = {"allocation": {"devices": {"results": [
                {"request": x["request"], "driver": x["driver"], "pool": node, "device": x["device"]}
                for x in r["placement"]]}}}
            p["status"] = {"phase": "Running", "startTime": iso(self.clock())}

    def finish_due(self):
        """Pods whose runtime has elapsed terminate (Succeeded). topo.lab/actual-runtime (fake only) lets a pod run
        longer than its announced topo.lab/runtime, i.e. an under-estimate."""
        for p in self.pods.values():
            st = p["status"]
            if st.get("phase") != "Running":
                continue
            start = adapter.ts(st["startTime"])
            a = p["metadata"]["annotations"]
            run = float(a.get("topo.lab/actual-runtime", a.get("topo.lab/runtime", 900)))
            if self.clock() >= start + run:
                p["status"] = {"phase": "Succeeded", "startTime": st["startTime"], "containerStatuses": [
                    {"state": {"terminated": {"startedAt": st["startTime"], "finishedAt": iso(start + run)}}}]}


@pytest.fixture
def env():
    t = [T0]
    k = FakeKube(lambda: t[0])
    c = Controller(k, CFG, TOPO, clock=lambda: t[0], log=lambda *_: None)
    return t, k, c


def roots(k, name):
    c = k.claims[name + "-topo"]
    res = c["status"]["allocation"]["devices"]["results"]
    rs = set()
    for r in res:
        for s in k.slices:
            if s["spec"]["driver"] == r["driver"]:
                for d in s["spec"].get("devices") or []:
                    if d["name"] == r["device"]:
                        rs.add(d["attributes"][topo.PCIE]["string"])
    return res, rs


def blocking_state(k, t, short=60, actual=None):
    k.hold("b-n1", "n1", ["gpu-0", "gpu-2", "gpu-4"], 3600, t[0] - 10)
    k.hold("b-n2a", "n2", ["gpu-0", "gpu-1"], 3600, t[0] - 10)
    k.hold("b-n2b", "n2", ["gpu-2"], short, t[0] - 10, actual)   # frees n2 :00 to 2 free GPUs after `short` s (-10 s ago)


# ---------------------------------------------------------------------------------------------- admission
def test_mutate_adds_gate_claim_and_container_claim():
    pod = {"metadata": {"name": "p", "namespace": "topo-demo", "annotations": {"topo.lab/class": "io_heavy"}},
           "spec": {"containers": [{"name": "a"}, {"name": "b"}], "resourceClaims": [{"name": "x", "resourceClaimName": "y"}]}}
    out = mutate.mutate(pod, CFG)
    assert out["spec"]["schedulingGates"] == [{"name": "topo.lab/placement"}]
    assert out["spec"]["resourceClaims"] == [{"name": "x", "resourceClaimName": "y"}, {"name": "topo", "resourceClaimName": "p-topo"}]
    assert out["spec"]["containers"][0]["resources"]["claims"] == [{"name": "topo"}]
    assert "resources" not in out["spec"]["containers"][1]
    assert mutate.mutate(out, CFG) == out                      # idempotent
    assert "schedulingGates" not in pod["spec"]                # input not modified


def test_mutate_container_annotation_and_non_opted_in():
    pod = {"metadata": {"name": "p", "namespace": "topo-demo",
                        "annotations": {"topo.lab/class": "training", "topo.lab/container": "b"}},
           "spec": {"containers": [{"name": "a"}, {"name": "b"}]}}
    out = mutate.mutate(pod, CFG)
    assert "resources" not in out["spec"]["containers"][0] and out["spec"]["containers"][1]["resources"]["claims"]
    plain = {"metadata": {"name": "q", "namespace": "topo-demo"}, "spec": {"containers": [{"name": "a"}]}}
    other_ns = {"metadata": {"name": "r", "namespace": "default", "annotations": {"topo.lab/class": "io_heavy"}},
                "spec": {"containers": [{"name": "a"}]}}
    assert mutate.mutate(plain, CFG) is plain and mutate.mutate(other_ns, CFG) is other_ns


def test_mutate_rejects_generate_name():
    pod = {"metadata": {"generateName": "p-", "namespace": "topo-demo", "annotations": {"topo.lab/class": "generic"}},
           "spec": {"containers": [{"name": "a"}]}}
    with pytest.raises(ValueError, match="generateName"):
        mutate.mutate(pod, CFG)


def test_admission_policies_shape():
    objs = mutate.policies(CFG)
    assert [o["kind"] for o in objs] == ["MutatingAdmissionPolicy", "MutatingAdmissionPolicyBinding",
                                        "ValidatingAdmissionPolicy", "ValidatingAdmissionPolicyBinding"]
    expr = objs[0]["spec"]["mutations"][0]["applyConfiguration"]["expression"]
    assert "topo.lab/placement" in expr and "'-topo'" in expr and "variables.target" in expr


# ---------------------------------------------------------------------------------------------- adapter
def test_adapter_inventory_matches_the_simulator_model(env):
    t, k, c = env
    inv = adapter.scoring_inventory(k.snap(), TOPO)
    ref = Inventory.from_topology(TOPO)
    assert [(g.node, g.name, g.root) for g in inv.gpus] == [(g.node, g.name, g.root) for g in ref.gpus]
    assert all(g.uuid for g in inv.gpus) and not inv.used


def test_adapter_job_like_enrich(env):
    t, k, c = env
    k.submit("j", T0, **{"class": "io_heavy", "gpus": 2, "nic": "true", "runtime": 1200})
    p = k.pods["j"]
    task = adapter.task_of(p, CFG)
    est, src = adapter.estimate_of(p, task, CFG, c.history)
    job = adapter.job_of(p, task, est, c.inv0)
    assert (est, src) == (1200.0, "annotation")
    assert job["tiers"] == ["root", "node"] and job["c"] == 0.3 and job["arrived"] == T0
    k.submit("d", T0, **{"class": "training", "gpus": 2})
    assert adapter.estimate_of(k.pods["d"], adapter.task_of(k.pods["d"], CFG), CFG, c.history) == (1800.0, "class_default")


@pytest.mark.parametrize("ann,msg", [({"class": "magic"}, "topo.lab/class"), ({"class": "generic", "gpus": "two"}, "integer"),
                                     ({"class": "generic", "nic": "maybe"}, "true or false"),
                                     ({"class": "generic", "policy": "delay"}, "topo.lab/policy")])
def test_bad_annotations_are_reported_not_placed(env, ann, msg):
    t, k, c = env
    k.submit("bad", T0, **ann)
    s = c.reconcile(k.snap())
    assert s["errors"] and msg in s["errors"][0][1]
    assert not k.claims and k.pods["bad"]["metadata"]["annotations"]["topo.lab/decision"] == "error"


# ---------------------------------------------------------------------------------------------- lifecycles
def test_l2_empty_cluster_full_lifecycle(env):
    t, k, c = env
    k.submit("job", T0, **{"class": "io_heavy", "gpus": 2, "nic": "true", "runtime": 1200})
    assert k.pods["job"]["spec"]["schedulingGates"] and not k.claims          # ADMITTED + GATED, no claim yet
    s = c.reconcile(k.snap())
    assert s["placed"] == ("job", "root")
    claim = k.claims["job-topo"]
    assert claim["metadata"]["ownerReferences"][0]["uid"] == "uid-job"         # CLAIMED, owned by the pod
    assert claim["spec"]["devices"]["requests"][0]["firstAvailable"][0]["name"] == "pick1"
    assert k.pods["job"]["spec"]["schedulingGates"] == []                      # RELEASED
    res, rs = roots(k, "job")
    assert len(rs) == 1 and sum(r["request"].startswith("gpus") for r in res) == 2   # GPUs + NIC on one root
    assert any(r["request"] == "gpus/pick1" for r in res)                      # the pinned pick was used
    tm = c.timings[-1]                                                         # latency hooks (no effect on decisions)
    assert tm["pod"] == "job" and tm["decision"] == "place:root" and tm["snapshot_ms"] is None
    assert all(tm[k] >= 0 for k in ("decide_ms", "reasons_ms", "claim_build_ms", "create_ms", "ungate_ms"))
    assert tm["alloc_s"] is not None
    assert k.pods["job"]["status"]["phase"] == "Running"                       # RUNNING
    assert k.pods["job"]["metadata"]["annotations"]["topo.lab/decision"] == "place:root"
    t[0] += 1201
    k.finish_due()
    s = c.reconcile(k.snap())
    assert s["released"] == ["job"] and "job-topo" not in k.claims             # DONE: claim deleted, devices free
    assert c.history.median(("topo-demo", "busybox:1.36", 2)) == pytest.approx(1200.0)
    assert [e[1] for e in k.events] == ["TopoPlace", "TopoDone"]


def test_l3_policy_c_waits_then_lands_on_root(env):
    t, k, c = env
    blocking_state(k, t)
    k.submit("job", T0, **{"class": "io_heavy", "gpus": 2, "nic": "true", "runtime": 1200})
    s = c.reconcile(k.snap())
    assert s["waiting"] == ["job"] and "job-topo" not in k.claims
    ann = k.pods["job"]["metadata"]["annotations"]
    assert ann["topo.lab/decision"] == "wait"
    # C compares waiting for root (blocker ends in 50 s: 50 + 1200 = 1250) with falling back now (1200 x factor_2).
    # frag_aware's best node-tier placement is on n3 (cross-root, quality 0.4: it keeps n1 :80's 4 GPUs intact), so
    # factor_2 = 0.7 + 0.3 / 0.4 = 1.45 -> 1740 s. (Plan 09 guessed ~1394 s from n1 :80, quality 0.65; per the plan,
    # the code's number is the one to trust.)
    assert "root: E[wait] 50s, completion 1250s" in ann["topo.lab/ewait"]
    assert "node: E[wait] 0s, completion 1740s" in ann["topo.lab/ewait"]
    assert "root:" in ann["topo.lab/reason"] and "constraint" in ann["topo.lab/reason"]   # explain names the stage
    assert c.timers["job"] == pytest.approx(T0 + 50)
    t[0] += 51
    k.finish_due()
    s = c.reconcile(k.snap())       # releases the finished blocker's claim AND decides on the freed state (same pass)
    assert s["released"] == ["b-n2b"] and s["placed"] == ("job", "root")
    res, rs = roots(k, "job")
    assert rs == {"pci0000:00"} and {r["pool"] for r in res} == {"n2"}


def test_l4_policy_a_falls_back_immediately(env):
    t, k, c = env
    blocking_state(k, t)
    k.submit("job", T0, **{"class": "io_heavy", "gpus": 2, "nic": "true", "runtime": 1200, "policy": "immediate"})
    s = c.reconcile(k.snap())
    assert s["placed"] == ("job", "node")
    alts = [a["name"] for a in k.claims["job-topo"]["spec"]["devices"]["requests"][0]["firstAvailable"]]
    assert "root" not in alts and alts[-1] == "node"         # ladder from the decided tier down


def test_l5_short_job_falls_back(env):
    t, k, c = env
    blocking_state(k, t)
    k.submit("job", T0, **{"class": "io_heavy", "gpus": 2, "nic": "true", "runtime": 60})
    assert c.reconcile(k.snap())["placed"] == ("job", "node")   # 50 + 60 = 110 > 60 x 1.45 = 87: waiting doesn't pay


def test_l6_required_waits_never_falls_back(env):
    t, k, c = env
    blocking_state(k, t, short=3600)
    k.submit("job", T0, **{"class": "io_heavy", "gpus": 2, "nic": "true", "runtime": 60, "locality": "required"})
    for when in (0, 1000, 2000, 3000):                       # 2000 and 3000 are beyond W_max = 1800
        t[0] = T0 + when
        k.finish_due()
        s = c.reconcile(k.snap())
        assert s["waiting"] == ["job"] and "job-topo" not in k.claims, when   # required never falls back to node
    t[0] = T0 + 3600                                         # the 3600 s blockers have finished
    k.finish_due()
    s = c.reconcile(k.snap())
    assert s["placed"] == ("job", "root")
    assert [a["name"] for a in k.claims["job-topo"]["spec"]["devices"]["requests"][0]["firstAvailable"]][-1] == "root"


def test_l7_underestimated_blocker_hits_wmax_cap(env):
    """The blocker announces 60 s but runs 3600 s. C waits (it expects root back in 50 s), keeps waiting while the
    heavy-tail rule stretches the blocker's estimate, and the W_max guard (120 s here) finally forces the fallback.
    (If C knew the blocker would run 3600 s it would fall back at once: waiting past W_max is never chosen.)"""
    t, k, c = env
    c2 = Controller(k, dict(CFG, wmax=120), TOPO, clock=lambda: t[0], log=lambda *_: None)
    blocking_state(k, t, short=60, actual=3600)
    k.submit("job", T0, **{"class": "io_heavy", "gpus": 2, "nic": "true", "runtime": 5000})
    assert c2.reconcile(k.snap())["waiting"] == ["job"]
    for dt in (61, 30):                                      # past the blocker's announced end: still waiting
        t[0] += dt
        k.finish_due()
        assert c2.reconcile(k.snap())["waiting"] == ["job"]
    assert "root: n2 allocated" in k.pods["job"]["metadata"]["annotations"]["topo.lab/reason"] or \
        "root:" in k.pods["job"]["metadata"]["annotations"]["topo.lab/reason"]
    t[0] = T0 + 120                                          # waited W_max
    assert c2.reconcile(k.snap())["placed"] == ("job", "node")


def test_fifo_one_placement_per_pass(env):
    t, k, c = env
    k.submit("a", T0, **{"class": "generic", "gpus": 1})
    k.submit("b", T0 + 1, **{"class": "generic", "gpus": 1})
    assert c.reconcile(k.snap())["placed"][0] == "a"
    assert c.reconcile(k.snap())["placed"][0] == "b"
