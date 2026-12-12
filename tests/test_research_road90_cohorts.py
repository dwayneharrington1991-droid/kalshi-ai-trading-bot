"""Tests for cohort separation. Pure functions; synthetic rows only."""
import pytest
import research_road90_cohorts as C


@pytest.mark.parametrize("price,cohort", [
    (0.001, "extreme_low"), (0.0999, "extreme_low"), (0.10, "ordinary"), (0.50, "ordinary"),
    (0.90, "ordinary"), (0.9001, "extreme_high"), (0.999, "extreme_high"),
])
def test_every_price_maps_to_exactly_one_cohort(price, cohort):
    assert C.cohort_of(price) == cohort


@pytest.mark.parametrize("bad", [0.0, 1.0, -0.1, 1.2])
def test_out_of_range_prices_are_refused(bad):
    with pytest.raises(ValueError):
        C.cohort_of(bad)


def test_summary_keeps_cohorts_separate_and_never_pools():
    rows = ([{"price": 0.05, "hit": 1}] * 100) + ([{"price": 0.50, "hit": 0}] * 100)
    s = C.summarize(rows)
    assert s["extreme_low"]["hit_rate"] == 1.0
    assert s["ordinary"]["hit_rate"] == 0.0
    assert s["extreme_high"]["verdict"] == "INSUFFICIENT"


def test_small_cohort_is_insufficient_with_no_rate():
    s = C.summarize([{"price": 0.03, "hit": 1}] * 5)
    assert s["extreme_low"] == {"n": 5, "verdict": "INSUFFICIENT", "hit_rate": None}


def test_single_cohort_summary_refuses_mixed_rows():
    rows = [{"price": 0.05, "hit": 1}, {"price": 0.50, "hit": 0}]
    with pytest.raises(C.MixedCohortError):
        C.summarize_one_cohort(rows, "extreme_low")


def test_single_cohort_summary_accepts_pure_rows():
    rows = [{"price": 0.05, "hit": 1}] * 100
    assert C.summarize_one_cohort(rows, "extreme_low")["hit_rate"] == 1.0
