from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_scalp_adaptive_targets as adaptive


def test_target_is_frozen_from_executable_decision_ask_and_respects_fee():
    assert adaptive.fixed_bid(.40, 1, 3) == .47
    assert adaptive.fixed_bid(.40, 0, 3) == .43
    assert adaptive.fixed_bid(.98, 1, 5) is None
    assert adaptive.pick({1: .80, 3: .72, 5: .63}) == 3
    assert adaptive.pick({1: .90, 3: .85, 5: .80, 8: .71, 12: .63}) == 8
    assert adaptive.pick({1: .66, 3: .80, 5: .75}) is None


def cohort(prefix):
    markets = []
    for i in range(12):
        ctx = dict(ticker=f"{prefix}{i}", decision=30, base=[.2], full=[.2])
        pnl = -.07 if prefix == "cal" else .08
        rows = {c: dict(ctx, seconds=100, event=adaptive.hz.TARGET_HIT, net=pnl, net_floor=-.4)
                for c in adaptive.OBJECTIVES}
        markets.append((ctx, rows, dict(net=-.02, net_floor=-.42, event=0, seconds=300)))
    return markets


def test_later_outcomes_cannot_rescue_failed_calibration(monkeypatch):
    def benchmark(train, cal, test, features, kind):
        return np.full((len(test), 10), .75), {}
    monkeypatch.setattr(adaptive.hz, "benchmark", benchmark)
    out = adaptive.evaluate([cohort("train"), cohort("cal"), cohort("test")], "base")
    assert out["status"] == "NO_POSITIVE_CALIBRATION_EDGE"
    assert out["adaptive_calibration"]["net_per_call"] == pytest.approx(-.07)
    assert out["adaptive_later"]["calls"] == 0
    assert out["fixed_table_later"]["net_per_call"] == pytest.approx(-.02)


def test_unobservable_pnl_stays_unresolved_and_counts_towards_drawdown():
    out = adaptive.summarize([("X", dict(net=None, net_floor=-.42, seconds=0, event=0))], 2)
    assert out["net_per_call"] is None and out["verified_target_outcomes"] == 0
    assert out["full_loss_imputed_max_drawdown"] == pytest.approx(.42)
    assert out["coverage"] == .5
    assert out["profitable_fraction_all_calls_bounds"] == [0., 1.]


def test_positive_calibration_releases_highest_supported_target_for_later_scoring(monkeypatch):
    def benchmark(train, cal, test, features, kind):
        return np.tile(np.linspace(.1, .75, 10), (len(test), 1)), {}
    monkeypatch.setattr(adaptive.hz, "benchmark", benchmark)
    out = adaptive.evaluate([cohort("train"), cohort("good"), cohort("test")], "base")
    assert out["status"] == "DEVELOPMENT_COMPARISON"
    assert out["adaptive_later"]["calls"] == 12
    assert out["adaptive_later"]["coverage"] == 1
    assert out["fixed_objective_later"]["1"]["net_per_eligible_opportunity_lower_bound"] == pytest.approx(.08)
    assert out["matched_fixed_table_later"]["calls"] == out["matched_adaptive_later"]["calls"] == 12
    assert out["fixed_targets"][3]["test_horizons"][120]["verified"] == 12
    assert 0 < out["fixed_targets"][3]["mean_estimated_time_seconds_given_hit"] < 300


def test_calibration_markets_do_not_count_toward_later_minimum(monkeypatch):
    def benchmark(*args):
        pytest.fail("a later cohort below its own minimum must not be evaluated")

    monkeypatch.setattr(adaptive.hz, "benchmark", benchmark)
    out = adaptive.evaluate([cohort("train"), cohort("cal"), cohort("test")[:1]], "base")
    assert out["status"] == "INSUFFICIENT_TRAINING_OR_CALIBRATION"
