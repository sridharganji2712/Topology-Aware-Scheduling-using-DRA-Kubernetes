"""FU2: subgroup analysis (post-hoc): definitions, shares, per-seed decomposition, c = 0 neutrality."""
import random

import simulate


def _runs(pol, c_scale=1.0, seeds=6, inter=4.0):
    return [simulate.run_one(dict(policy=pol, cfg={}, inter=inter, perf=True, sigma=0.0, bias=1.0, c_scale=c_scale,
                                  seed=s, tasks=60)) for s in range(seeds)]


def test_subgroups_are_defined_from_the_job_and_identical_across_arms():
    a, d = _runs("immediate"), _runs("completion")
    for ra, rd in zip(a, d):
        for g in simulate.SUBGROUPS:
            assert ra["sub"][g]["n"] == rd["sub"][g]["n"]        # same jobs in every arm of a seed


def test_subgroup_definitions_match_ladders():
    inv0 = simulate._inv0()
    jobs = simulate.enrich(simulate.workload(60, 4.0, random.Random(1), inv0), 1, inv0, True)
    for j in jobs:
        two = len(j["tiers"]) == 2
        assert simulate.SUBGROUPS["two_tier"](j) == two
        if two:   # preferred multi-GPU or NIC job, not 8 GPUs
            assert j["locality"] == "preferred" and (j["gpus"] > 1 or j["needs_nic"]) and j["gpus"] != 8
            assert simulate.SUBGROUPS["two_tier.training"](j) != simulate.SUBGROUPS["two_tier.io_heavy"](j)
        else:
            assert simulate.SUBGROUPS["one_tier"](j)


def test_shares_and_decomposition():
    runs = {"A": _runs("immediate"), "B": _runs("completion"), "C": _runs("completion_q")}
    checks = simulate.subgroup_sanity(runs, "A", "test")
    assert all(ok for _, ok, _ in checks), checks


def test_c0_zero_delta_in_every_subgroup():
    a = _runs("immediate", c_scale=0.0)
    for pol in ("completion", "completion_q"):
        r = _runs(pol, c_scale=0.0)
        for g in simulate.SUBGROUPS:
            for m, _ in simulate.SUB_METRICS:
                assert all(x == 0.0 for x in simulate.sub_paired(r, a, g, m)[2]), (pol, g, m)
