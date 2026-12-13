import math
from dataclasses import replace

import pytest

import research_road90_settlement_scenario as s


RULE = s.Rule("KX-T", "OFFICIAL", "a" * 64, 100, 100., "greater", 4, 1, 1)


def test_observed_prefix_and_covariance_of_remaining_average():
    ref = s.Tick("OFFICIAL", 96, 96, 100.)
    out = s.estimate(RULE, decision=96, reference=ref, average_ticks=[ref], sigma_per_sqrt_sec=2.)
    assert out["observed_sample_count"] == 1 and out["projected_mean"] == 100.
    assert out["projected_standard_deviation"] == pytest.approx(2 * math.sqrt(14 / 16))
    assert out["p_up"] == .5 and out["calibrated"] is False


def test_missing_observed_or_future_receipts_fail_closed():
    ref = s.Tick("OFFICIAL", 96, 96, 100.)
    kw = dict(decision=96, reference=ref, sigma_per_sqrt_sec=2.)
    assert s.estimate(RULE, **kw, average_ticks=[])["p_up"] is None
    assert s.estimate(RULE, **kw, average_ticks=[replace(ref, receipt_t=97)])["p_up"] is None


def test_proxy_is_explicit_and_equality_follows_registered_operator():
    ref = s.Tick("PROXY", 96, 96, 100.)
    kw = dict(decision=96, reference=ref, average_ticks=[ref], sigma_per_sqrt_sec=0.)
    assert s.estimate(RULE, **kw)["p_up"] is None
    assert s.estimate(RULE, **kw, proxy_index="PROXY")["p_up"] == 0.
    result = s.estimate(replace(RULE, operator="greater_or_equal"), **kw, proxy_index="PROXY")
    assert result["p_up"] == 1. and result["reference_kind"] == "proxy"
