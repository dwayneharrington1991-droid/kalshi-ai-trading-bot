from dataclasses import replace

import numpy as np
import pytest

from research_road90_settlement_scenario import Rule, Tick
from research_road94_collective_btc import asof_minute, paired_hour_interval
from research_road94_collective_receipts import Forecast, collective_features, value_scenario


def test_minute_not_visible_until_close_plus_latency():
    np.testing.assert_array_equal(asof_minute(np.array([0, 60, 120]), np.array([62, 63, 122, 123]), 3),
                                  [-1, 0, 0, 1])


def test_paired_interval_needs_independent_time_blocks_and_keeps_sign():
    assert paired_hour_interval(np.full(40, .01), np.arange(40)) is None
    result = paired_hour_interval(np.full(36, -.001), np.repeat(np.arange(12), 3) * 3600)
    assert result["interval_95_diagnostic"] == pytest.approx([-.001, -.001])


def test_collective_requires_all_registered_venues_and_rejects_duplicates():
    class Feed:
        def __init__(self, pressure):
            self.pressure = pressure

        def features(self, decision, side):
            return [self.pressure] * 10

    expected = ("coinbase", "kraken")
    feeds = {"coinbase": Feed(-1), "kraken": Feed(1)}
    assert collective_features(feeds, expected, 30, "UP")["collective"][10] == 2
    assert collective_features({"coinbase": feeds["coinbase"]}, expected, 30, "UP") is None
    with pytest.raises(ValueError, match="distinct"):
        collective_features(feeds, ("coinbase", "coinbase"), 30, "UP")


def test_fair_value_adjusts_only_the_unobserved_official_average():
    sha = "a" * 64
    rule = Rule("sample", "BR", sha, 100, 100., "greater", 5, 1, 0)
    at = 98
    reference = Tick("BR", at, at, 100.)
    known = [Tick("BR", k, k, 100.) for k in (96, 97, 98)]
    forecast = Forecast(100., 5, at, at, at, sha)
    result = value_scenario(rule, decision=at, reference=reference, average_ticks=known, sigma=.1,
                            forecast=forecast, artifact_sha=sha)
    assert result["forecast_average_shift"] == pytest.approx((.2 + .4) / 5)
    assert result["p_up"] > result["zero_drift_p_up"]
    with pytest.raises(ValueError, match="late"):
        value_scenario(rule, decision=at, reference=reference, average_ticks=known, sigma=.1,
                       forecast=replace(forecast, locked_at=at + 1), artifact_sha=sha)
    with pytest.raises(ValueError, match="unofficial"):
        value_scenario(rule, decision=at, reference=replace(reference, index="spot"), average_ticks=known, sigma=.1,
                       forecast=forecast, artifact_sha=sha)


def test_receipt_loader_checks_maturity_before_opening_files(tmp_path, monkeypatch):
    from research_sledgehammer_cohort import Registry
    from scripts import research_road94_collective_receipts as receipts

    start = receipts.NEW_RECORDING_START
    plan = Registry("b" * 64, {"fit": (start, start + 900)}, start - 1)
    monkeypatch.setattr(receipts, "guard_cohort", lambda plan: None)
    with pytest.raises(ValueError, match="matured"):
        receipts.load_feed(tmp_path, "c" * 64, plan, "fit", now=lambda: start + 599)
