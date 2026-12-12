"""Tests for insufficient-sample reporting. Synthetic events only."""
import pytest
import research_road90_sample_report as R


def _ev(price, window, status):
    return {"warn_price": price, "window_s": window, "status": status}


def test_cell_below_minimum_is_insufficient_with_no_rate():
    r = R.report([_ev(0.42, 60, "MOVED")] * 5)
    assert r["cells"]["mid|60s"] == {"n": 5, "verdict": "INSUFFICIENT", "moved_rate": None}


def test_cell_at_minimum_is_computed():
    evs = [_ev(0.42, 60, "MOVED")] * 60 + [_ev(0.42, 60, "CENSORED")] * 40
    r = R.report(evs)
    assert r["cells"]["mid|60s"]["verdict"] == "COMPUTED" and r["cells"]["mid|60s"]["moved_rate"] == 0.6


def test_price_ranges_and_windows_are_separate_cells():
    evs = [_ev(0.05, 120, "MOVED")] * 100 + [_ev(0.42, 60, "MOVED")] * 100
    r = R.report(evs)
    assert set(r["cells"]) == {"extreme_low|120s", "mid|60s"}


def test_boundary_prices_fall_in_the_expected_range():
    assert R.range_of(0.10) == "low" and R.range_of(0.30) == "mid" and R.range_of(0.90) == "extreme_high"


def test_price_outside_unit_interval_is_refused():
    with pytest.raises(ValueError):
        R.range_of(1.5)


def test_events_missing_price_or_window_are_not_counted():
    r = R.report([{"warn_price": None, "window_s": 60, "status": "MOVED"}])
    assert r["cells"] == {}
