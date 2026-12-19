"""Cross-exchange synchronisation (R90-205). Synthetic series only; no predictive claim."""
import math

import research_road90_xsync as X


def test_latest_at_is_causal_and_age_limited():
    s = [(0.0, 100.0), (10.0, 101.0)]
    assert X.latest_at(s, 9.0, 10.0) == (0.0, 100.0)
    assert X.latest_at(s, 9.0, 5.0) is None           # 9 s old, limit 5 s
    assert X.latest_at(s, 10.5, 5.0) == (10.0, 101.0)
    assert X.latest_at(s, -1.0, 5.0) is None          # nothing received yet


def test_future_external_price_never_used():
    s = [(50.0, 100.0)]
    assert X.latest_at(s, 40.0, 100.0) is None


def test_btc_return_in_basis_points_both_ends_causal():
    ext = [(0.0, 100.0), (60.0, 101.0)]
    assert math.isclose(X.btc_log_return_bps(ext, 60.0, 60.0), 1e4 * math.log(1.01), rel_tol=1e-9)


def test_stale_external_end_gives_none():
    ext = [(0.0, 100.0), (60.0, 101.0)]
    assert X.btc_log_return_bps(ext, 80.0, 60.0) is None   # latest external price (t=60) is 20 s old at t=80


def test_kalshi_move_in_cents_and_missing_none():
    kal = [(0.0, 0.40), (60.0, 0.47)]
    assert X.kalshi_move_cents(kal, 60.0, 60.0) == 7.0
    assert X.kalshi_move_cents([(60.0, 0.47)], 60.0, 60.0) is None


def test_lag_gap_reports_both_normalised_moves_or_none():
    ext = [(0.0, 100.0), (60.0, 101.0)]
    kal = [(0.0, 0.40), (60.0, 0.41)]
    out = X.lag_gap_bps(ext, kal, 60.0, 60.0)
    assert out["kalshi_move_cents"] == 1.0 and out["btc_return_bps"] > 0
    assert X.lag_gap_bps(ext, [(60.0, 0.41)], 60.0, 60.0) is None


def test_sync_report_exposes_ages():
    ext = [(0.0, 100.0)]
    kal = [(8.0, 0.4)]
    rep = X.sync_report(ext, kal, 10.0)
    assert rep == {"external_age_s": None, "kalshi_age_s": 2.0}   # external price 10 s old exceeds the 5 s limit
