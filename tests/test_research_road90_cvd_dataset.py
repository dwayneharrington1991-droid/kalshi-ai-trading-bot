"""Software tests for CVD features in the research dataset and exact-decimal book sizes (R90-203, 90166).
Synthetic inputs only; no predictive or accuracy claim is made by these tests."""
from decimal import Decimal

import research_road90_dataset as ds
from research_road90_book import Book


def test_cvd_is_signed_causal_and_window_bounded():
    idx = ds._cvd_index([(10.0, 3.0), (20.0, -1.0), (30.0, 5.0), (45.0, 100.0)])
    assert ds._cvd_at(idx, t=30.0, window_s=25, intervals=[(0.0, None)]) == 3.0 - 1.0 + 5.0  # (5, 30]
    assert ds._cvd_at(idx, t=30.0, window_s=10, intervals=[(0.0, None)]) == 5.0              # (20, 30]
    assert ds._cvd_at(idx, t=30.0, window_s=60, intervals=[(-100.0, None)]) == 7.0           # 45 s trade is after t


def test_cvd_missing_before_trade_coverage_not_zero():
    idx = ds._cvd_index([(50.0, 1.0)])
    assert ds._cvd_at(idx, t=30.0, window_s=60, intervals=[(20.0, None)]) is None  # window starts before coverage
    assert ds._cvd_at(None, t=30.0, window_s=60, intervals=[(20.0, None)]) is None
    assert ds._cvd_at(None, t=30.0, window_s=60, intervals=[(-100.0, None)]) == 0.0  # covered, no trades


def test_book_residue_does_not_leave_phantom_level():
    book = Book("T")
    book.apply_snapshot({"yes_dollars_fp": [["0.4000", "1000000.37"]], "no_dollars_fp": [["0.5000", "10"]]}, 0.0)
    for _ in range(1000):
        book.apply_delta({"side": "yes", "price_dollars": "0.4000", "delta_fp": "0.13"}, 1.0)
        book.apply_delta({"side": "yes", "price_dollars": "0.4000", "delta_fp": "-0.13"}, 1.0)
    assert book.yes[0.4] == Decimal("1000000.37")  # level still present and exact after 1000 round trips
    book.apply_delta({"side": "yes", "price_dollars": "0.4000", "delta_fp": "-1000000.37"}, 2.0)
    assert 0.4 not in book.yes  # fully removed, not a positive residue
    assert book.top() is None or book.top()["bid"] != 0.4


def test_codex_gap_reproduction_is_missing_not_zero():
    """Prior trade at t=1, feed gap at t=75, reconnect at t=90, decision at t=120: the 60 s window crosses the gap."""
    idx = ds._cvd_index([(1.0, 5.0)])
    intervals = [(0.0, 75.0), (90.0, None)]
    assert ds._cvd_at(idx, t=120.0, window_s=60, intervals=intervals) is None


def test_window_entirely_inside_one_interval_is_valid():
    idx = ds._cvd_index([(65.0, 2.0)])
    assert ds._cvd_at(idx, t=70.0, window_s=60, intervals=[(0.0, 75.0), (90.0, None)]) == 2.0


def test_stale_interval_that_ended_before_decision_is_missing():
    assert ds._covered([(0.0, 50.0)], t=60.0, window_s=30.0) is False


def test_no_intervals_means_missing_even_with_trades():
    idx = ds._cvd_index([(10.0, 1.0)])
    assert ds._cvd_at(idx, t=30.0, window_s=60, intervals=[]) is None


def test_reconnect_boundary_splits_coverage():
    # covered 0-75, then disconnected until 90: a window ending at 85 cannot be covered
    assert ds._covered([(0.0, 75.0), (90.0, None)], t=85.0, window_s=20.0) is False
    assert ds._covered([(0.0, 75.0), (90.0, None)], t=100.0, window_s=5.0) is True
