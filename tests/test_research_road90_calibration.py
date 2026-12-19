"""Calibration tests on synthetic data. The sample floor and single-class refusal are enforced."""
import numpy as np
import pytest
import research_road90_calibration as C


def test_reliability_refuses_below_floor_and_reports_no_rate():
    r = C.reliability([0.2] * 50, [0] * 50)
    assert r["status"] == "insufficient" and r["bins"] is None


def test_reliability_bins_on_synthetic_data():
    rng = np.random.default_rng(0)
    p = rng.uniform(size=400)
    y = (rng.uniform(size=400) < p).astype(float)
    r = C.reliability(p, y)
    assert r["status"] == "ok" and sum(b["n"] for b in r["bins"]) == 400


def test_out_of_range_probability_is_refused():
    with pytest.raises(ValueError):
        C.reliability([1.2] * 200, [1] * 200)


def test_platt_refuses_single_class_and_small_samples():
    assert C.fit_platt([0.5] * 200, [1] * 200)["status"] == "insufficient"
    assert C.fit_platt([0.5] * 20, [0, 1] * 10)["status"] == "insufficient"


def test_platt_fit_is_deterministic_and_digest_recorded():
    rng = np.random.default_rng(1)
    p = rng.uniform(0.05, 0.95, size=300)
    y = (rng.uniform(size=300) < p).astype(float)
    a1 = C.fit_platt(p, y)
    a2 = C.fit_platt(p, y)
    assert a1["status"] == "ok" and a1 == a2 and len(a1["digest"]) == 64


def test_apply_requires_a_fitted_calibration():
    with pytest.raises(ValueError):
        C.apply_platt({"status": "insufficient"}, [0.5])
