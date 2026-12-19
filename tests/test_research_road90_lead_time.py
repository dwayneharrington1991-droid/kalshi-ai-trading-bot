"""Tests for per-event lead time. Synthetic series only."""
import pytest
import research_road90_lead_time as L


def test_first_significant_move_gives_the_lead_time():
    r = L.measure(100.0, 0.40, [101, 103, 110], [0.40, 0.41, 0.43])
    assert r["status"] == "MOVED" and r["lead_s"] == 10.0 and r["move_dollars"] == 0.03


def test_move_below_the_significant_threshold_is_not_counted():
    r = L.measure(100.0, 0.40, [101, 105], [0.41, 0.415])
    assert r["status"] == "CENSORED" and r["lead_s"] is None


def test_no_move_within_horizon_is_censored_not_zero():
    r = L.measure(100.0, 0.40, [500.0], [0.50], horizon_s=300.0)
    assert r["status"] == "CENSORED" and r["lead_s"] is None


def test_no_data_after_warning_is_reported_not_guessed():
    r = L.measure(100.0, 0.40, [50.0], [0.50])
    assert r["status"] == "NO_DATA_AFTER_WARNING" and r["lead_s"] is None


def test_price_drops_do_not_count_as_the_warned_direction():
    r = L.measure(100.0, 0.40, [101, 102], [0.30, 0.25])
    assert r["status"] == "CENSORED"


@pytest.mark.parametrize("bad", [0.0, 1.0])
def test_warning_price_must_be_a_probability(bad):
    with pytest.raises(ValueError):
        L.measure(100.0, bad, [101], [0.5])


def test_unequal_series_are_refused():
    with pytest.raises(ValueError):
        L.measure(100.0, 0.4, [101, 102], [0.5])
