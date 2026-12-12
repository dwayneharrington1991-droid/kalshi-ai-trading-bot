"""Software tests for the setup detectors. Synthetic rows only."""
import research_road90_detectors as d


def test_momentum_continuation_requires_both_windows():
    assert d.momentum_continuation({"mom_60s": 0.03, "mom_120s": 0.02}) is True
    assert d.momentum_continuation({"mom_60s": 0.03, "mom_120s": 0.01}) is False
    assert d.momentum_continuation({"mom_60s": None, "mom_120s": 0.05}) is None


def test_failed_breakout_needs_two_cents_below_prior_high():
    assert d.failed_breakout({"max_bid_120s": 0.50, "exit_bid_now": 0.48}) is True
    assert d.failed_breakout({"max_bid_120s": 0.50, "exit_bid_now": 0.49}) is False


def test_sweep_recovery_needs_three_cents_above_prior_low():
    assert d.liquidity_sweep_recovery({"min_bid_120s": 0.40, "exit_bid_now": 0.43}) is True
    assert d.liquidity_sweep_recovery({"min_bid_120s": 0.40, "exit_bid_now": 0.42}) is False


def test_compression_threshold():
    assert d.volatility_compression({"range_120s": 0.02}) is True
    assert d.volatility_compression({"range_120s": 0.021}) is False


def test_evaluate_arithmetic_and_unknown_features_excluded():
    rows = [
        {"mom_60s": 0.03, "mom_120s": 0.03, "hit_180s_25c": 1},
        {"mom_60s": 0.03, "mom_120s": 0.03, "hit_180s_25c": 1},
        {"mom_60s": -0.01, "mom_120s": -0.01, "hit_180s_25c": 0},
        {"mom_60s": None, "mom_120s": None, "hit_180s_25c": 1},  # unknown feature: excluded from detector
    ]
    out = d.evaluate(rows, "hit_180s_25c")
    mc = out["momentum_continuation"]
    assert mc["fired_n"] == 2 and mc["fired_hit_rate"] == 1.0
    assert mc["not_fired_n"] == 1 and mc["not_fired_hit_rate"] == 0.0
    assert out["baseline_base_rate"]["fired_n"] == 4
