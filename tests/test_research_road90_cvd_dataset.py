"""Software tests for CVD features in the research dataset and exact-decimal book sizes (R90-203, 90166).
Synthetic inputs only; no predictive or accuracy claim is made by these tests."""
from decimal import Decimal

import research_road90_dataset as ds
from research_road90_book import Book


def test_cvd_is_signed_causal_and_window_bounded():
    idx = ds._cvd_index([(10.0, 3.0), (20.0, -1.0), (30.0, 5.0), (45.0, 100.0)])
    assert ds._cvd_at(idx, t=30.0, window_s=25, coverage_start=0.0) == 3.0 - 1.0 + 5.0  # (5, 30]
    assert ds._cvd_at(idx, t=30.0, window_s=10, coverage_start=0.0) == 5.0              # (20, 30]
    assert ds._cvd_at(idx, t=30.0, window_s=60, coverage_start=-100.0) == 7.0           # 45 s trade is after t


def test_cvd_missing_before_trade_coverage_not_zero():
    idx = ds._cvd_index([(50.0, 1.0)])
    assert ds._cvd_at(idx, t=30.0, window_s=60, coverage_start=20.0) is None  # window starts before coverage
    assert ds._cvd_at(None, t=30.0, window_s=60, coverage_start=20.0) is None
    assert ds._cvd_at(None, t=30.0, window_s=60, coverage_start=-100.0) == 0.0  # covered, no trades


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
