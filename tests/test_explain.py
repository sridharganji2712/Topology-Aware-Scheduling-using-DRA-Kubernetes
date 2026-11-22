"""Phase 1: feasibility check (explain.py). Golden reasons (plan §5) + positive control against the live run.

Expected stages follow from the real topology.yaml (n1 8 GPUs :00/:80 + NIC :00, n2 4 GPUs + NIC :00, n3 one GPU per
root + NICs :80/:90, n4 partitions, n5 shareable). Nodes whose DeviceClass selects nothing report class_cel.
"""
import json
import os

import pytest

import explain
import topo

TOPO = topo.load_topology()
SC = {s["id"]: s for s in topo.load_scenarios()}
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIVE = os.path.join(HERE, "results", "results-20261105-025110.json")


def target(sid):
    """Replay the scenario offline (holds and earlier claims allocated) and return the LAST claim's report."""
    return explain.explain_scenario(SC[sid], TOPO)[-1]


def stage(rep, node):
    return rep["nodes"][node]["stage"]


def reason(rep, node):
    return rep["nodes"][node]["reason"]


# ------------------------------------------------------------------ golden cases (plan §5)
def test_c1_count():
    r = target("C1")
    assert not r["feasible"]
    assert [stage(r, n) for n in ("n1", "n2", "n3")] == ["count"] * 3
    assert "only 8 matching" in reason(r, "n1") and "needs 9" in reason(r, "n1")
    assert stage(r, "n4") == stage(r, "n5") == "class_cel"


def test_c2_selector_matches_nothing():
    r = target("C2")
    assert not r["feasible"]
    for n in ("n1", "n2", "n3"):
        assert stage(r, n) == "selector" and "matches 0" in reason(r, n)


def test_c3_missing_deviceclass():
    r = target("C3")
    assert all(x["stage"] == "deviceclass" and "topo-missing does not exist" in x["reason"] for x in r["nodes"].values())


def test_c4_constraint_on_n3_selector_elsewhere():
    r = target("C4")
    assert stage(r, "n3") == "constraint"
    assert "pci0000:10" in reason(r, "n3") and "nic 0/1" in reason(r, "n3")
    assert stage(r, "n1") == stage(r, "n2") == "selector"


def test_c5_all_with_one_held():
    r = target("C5")
    assert stage(r, "n2") == "allocated"
    assert "All: 1 of 4 matching devices already allocated" in reason(r, "n2")


@pytest.mark.parametrize("sid", ["S5d", "G2"])
def test_s5d_g2_largest_root_group_is_4(sid):
    r = target(sid)
    assert not r["feasible"]
    assert stage(r, "n1") == "constraint"
    assert "best pci0000:00: gpus 4/5, nic 1/1" in reason(r, "n1")
    # n2 and n3 have only 4 GPUs in total, so they already fail at the count stage (deviation from the plan's
    # single "constraint" reason, recorded in docs/06): the narrowing reports the FIRST stage that fails per node.
    assert stage(r, "n2") == stage(r, "n3") == "count"
    assert "only 4 matching" in reason(r, "n2")


def test_f2_no_root_with_nic_has_two_free():
    r = target("F2")
    assert not r["feasible"]
    assert stage(r, "n1") == "constraint" and "gpus 1/2, nic 1/1" in reason(r, "n1")
    assert stage(r, "n3") == "constraint"
    assert stage(r, "n2") == "allocated" and "1 free, request needs 2" in reason(r, "n2")


def test_g11_memory_floor():
    r = target("G11")
    for n in ("n1", "n2", "n3"):
        assert stage(r, n) == "selector" and "matches 0" in reason(r, n)


def test_s3c_ninth_partition():
    reps = explain.explain_scenario(SC["S3c"], TOPO)
    assert [x["feasible"] for x in reps] == [True] * 8 + [False]
    r = reps[-1]
    assert stage(r, "n4") == "allocated" and "8 of 8 matching devices already allocated" in reason(r, "n4")


def test_s3e_second_share():
    r = target("S3e")
    assert stage(r, "n5") == "capacity"
    assert "32Gi memory left on gpu-0, less than 48Gi requested" in reason(r, "n5")


def test_b8b_second_60g():
    r = target("B8b")
    assert stage(r, "n2") == "capacity"
    assert "40G ingressBandwidth left on nic-0, less than 60G requested" in reason(r, "n2")


# ------------------------------------------------------------------ extra cases beyond the plan's table
def test_b2b_admission_label():
    r = target("B2b")
    assert all(x["stage"] == "admission" for x in r["nodes"].values())


def test_b3a_taint_and_toleration():
    reps = explain.explain_scenario(SC["B3a"], TOPO)
    untol, tol = reps
    assert stage(untol, "n2") == "taint" and "NoSchedule" in reason(untol, "n2")
    assert tol["nodes"]["n2"]["feasible"]


def test_b1c_first_available_picks_two():
    r = target("B1c")
    assert r["nodes"]["n1"]["alternative"] == "gpus/two" and r["nodes"]["n1"]["feasible"]
    five = r["alternatives"][0]
    assert five["alternative"] == "gpus/five" and five["nodes"]["n1"]["stage"] == "constraint"


def test_g1_placement_matches_live_first_fit():
    # live G1 on n1 got gpu-0, gpu-2 (:00) + nic-0: the first-fit placement must be the same on n1
    r = target("G1")
    devs = sorted(p["device"] for p in r["nodes"]["n1"]["placement"])
    assert devs == ["gpu-0", "gpu-2", "nic-0"]


def test_unsupported_expression_is_reported_not_guessed():
    claim = topo.claim_obj("x", [topo.gpu_req("gpu", cel='device.name == "gpu-0"')])
    r = explain.explain(claim, explain.offline_inventory(TOPO))
    assert not r["feasible"]
    assert stage(r, "n1") == "selector" and "unsupported expression" in reason(r, "n1")


# ------------------------------------------------------------------ CEL subset
@pytest.fixture(scope="module")
def devs():
    inv = explain.offline_inventory(TOPO)
    return {(d.node, d.name): d for d in inv.devices}


@pytest.mark.parametrize("expr,node,dev,want", [
    ('device.driver == "gpu-n1.example.com"', "n1", "gpu-0", True),
    ("device.driver in ['gpu-n1.example.com', 'gpu-n2.example.com']", "n3", "gpu-0", False),
    ('device.attributes["gpu-n1.example.com"].index == 3', "n1", "gpu-3", True),
    ('device.attributes["resource.kubernetes.io"].pcieRoot == "pci0000:90"', "n3", "gpu-3", True),
    ('device.capacity["gpu-n4.example.com"].memory.compareTo(quantity("24Gi")) <= 0', "n4", "gpu-0-partition-1", True),
    ('device.capacity["gpu-n4.example.com"].memory.compareTo(quantity("24Gi")) <= 0', "n4", "gpu-0-full", False),
    ('(device.driver == "gpu-n2.example.com" && device.attributes["gpu-n2.example.com"].model == "H100") || '
     '(device.driver == "gpu-n1.example.com" && device.attributes["gpu-n1.example.com"].index == 0)', "n1", "gpu-0", True),
    ('device.attributes["gpu-n1.example.com"].index in [1, 3]', "n1", "gpu-1", True),
    ('(device.driver == "gpu-n5.example.com" && true)', "n5", "gpu-0", True),
    # a missing attribute is a CEL runtime error -> no match (the lab guards every term with device.driver)
    ('device.attributes["gpu-n2.example.com"].model == "LATEST-GPU-MODEL"', "n1", "gpu-0", False),
])
def test_cel_patterns(devs, expr, node, dev, want):
    assert explain.Cel.get(expr).match(devs[(node, dev)]) is want


@pytest.mark.parametrize("expr", ['device.name == "x"', 'device.pool == "x"', "size(device.attributes) > 0",
                                  'device.attributes["d"].x.startsWith("a")'])
def test_cel_unsupported(expr):
    with pytest.raises(explain.Unsupported):
        explain.Cel.get(expr)


# ------------------------------------------------------------------ positive control (plan §5)
@pytest.fixture(scope="module")
def live_checks():
    return explain.positive_control(json.load(open(LIVE)), topo.load_scenarios(), TOPO)


def test_positive_control_against_live_run(live_checks):
    pos = [c for c in live_checks if c["kind"] == "positive"]
    bad = [c for c in pos if not c["ok"]]
    assert not bad, bad
    assert len(pos) >= 60, len(pos)            # guard against a vacuous pass (parsing found the live placements)


def test_negative_control_against_live_run(live_checks):
    neg = [c for c in live_checks if c["kind"] == "negative"]
    bad = [c for c in neg if not c["ok"]]
    assert not bad, bad
    assert len(neg) >= 12, len(neg)
