"""Phase 3: runtime estimation chain and simulator noise (plan §2.3, §7.1)."""
import random

import pytest

import simulate
from strictness import estimate


# ------------------------------------------------------------------ new job: annotation -> history -> class default
def test_annotation_wins():
    h = estimate.History()
    h.record(estimate.history_key("ns", "train", gpus=4), 10)
    job = {"annotations": {estimate.ANNOTATION: "33"}, "namespace": "ns", "name": "train", "gpus": 4, "cls": "training"}
    assert estimate.estimate_new(job, h) == (33.0, "annotation")


def test_history_median_when_no_annotation():
    h = estimate.History()
    key = estimate.history_key("ns", "train", gpus=4)
    for r in (100, 10, 20, 30, 40, 50):            # deque keeps the last 5: 10 20 30 40 50 -> median 30
        h.record(key, r)
    job = {"namespace": "ns", "name": "train", "gpus": 4, "cls": "training"}
    assert estimate.estimate_new(job, h) == (30.0, "history")


def test_history_key_uses_image_and_gpu_count():
    h = estimate.History()
    h.record(estimate.history_key("ns", image="img:1", gpus=2), 12)
    assert estimate.estimate_new({"namespace": "ns", "image": "img:1", "gpus": 2, "cls": "generic"}, h) == (12.0, "history")
    # different GPU count -> different key -> falls back to the class default
    assert estimate.estimate_new({"namespace": "ns", "image": "img:1", "gpus": 4, "cls": "generic"}, h) == (30.0, "class_default")


@pytest.mark.parametrize("cls,want", [("training", 45.0), ("io_heavy", 40.0), ("inference", 25.0), ("generic", 30.0)])
def test_class_default(cls, want):
    assert estimate.estimate_new({"cls": cls}, estimate.History()) == (want, "class_default")


def test_bad_annotation_falls_through():
    assert estimate.estimate_new({"annotations": {estimate.ANNOTATION: "soon"}, "cls": "io_heavy"}) == (40.0, "class_default")


# ------------------------------------------------------------------ running job: progress -> estimate -> heavy tail
def test_remaining_from_progress():
    assert estimate.remaining(50, 10, progress=0.25) == (pytest.approx(30.0), "progress")


def test_remaining_from_estimate():
    assert estimate.remaining(50, 10) == (40, "estimate")


def test_remaining_heavy_tail():
    assert estimate.remaining(50, 70) == (70, "heavy_tail")
    assert estimate.remaining(50, 50) == (50, "heavy_tail")


def test_remaining_ignores_invalid_progress():
    assert estimate.remaining(50, 10, progress=0) == (40, "estimate")
    assert estimate.remaining(50, 10, progress=1) == (40, "estimate")


# ------------------------------------------------------------------ simulator noise
def _jobs(seed, sigma, bias, inter=4.0):
    inv0 = simulate._inv0()
    return simulate.enrich(simulate.workload(60, inter, random.Random(seed), inv0), seed, inv0, True, sigma, bias)


@pytest.mark.parametrize("seed", range(10))
def test_sigma0_bias1_gives_est_equal_base(seed):
    assert all(j["est"] == j["base"] for j in _jobs(seed, 0.0, 1.0))


def test_noise_is_seeded_and_does_not_change_the_workload():
    a, b = _jobs(3, 1.0, 2.0), _jobs(3, 1.0, 2.0)
    assert [j["est"] for j in a] == [j["est"] for j in b]            # same noise for every arm
    clean = _jobs(3, 0.0, 1.0)
    strip = lambda js: [{k: v for k, v in j.items() if k != "est"} for j in js]
    assert strip(a) == strip(clean)                                  # arrivals, sizes, runtimes untouched
    assert any(j["est"] != j["base"] for j in a)


def test_bias_scales_estimates():
    a, b = _jobs(4, 0.0, 1.0), _jobs(4, 0.0, 5.0)
    assert all(y["est"] == pytest.approx(5 * x["est"]) for x, y in zip(a, b))
