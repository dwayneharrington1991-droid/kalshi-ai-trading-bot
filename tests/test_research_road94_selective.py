from dataclasses import replace

import numpy as np
import pytest

from research_road94_selective import (Row, apply_calibration, calibrator, first_warnings, fit, lower_bound,
                                       metrics, predict, qualified, threshold_curve)


def row(index, labels=(1, 1, 1, 1), t=12):
    return Row(f"market-{index}", 1800000000. + index * 3600, t, "UP",
               tuple(float(index % 7) for _ in range(10)), .65, labels, 0, 25., .10, 12.)


def test_unresolved_counts_against_precision_but_known_rejection_resolves():
    eligible = [row(0), row(1, (1, None, 1, 1)), row(2, (0, None, None, None))]
    report = metrics(eligible, eligible)
    assert report["unresolved_warnings"] == 1
    assert report["wrong_or_late_warnings"] == 1
    assert report["precision_conservative"] == pytest.approx(1 / 3)
    assert report["precision_upper_if_all_missing_hit"] == pytest.approx(2 / 3)


def test_single_warning_per_market_uses_earliest_not_later_higher_score():
    early = row(0, (0, None, None, None), t=10)
    late = row(0, t=30)
    assert first_warnings([late, early], [.99, .95], .94) == [early]


def test_qualification_rejects_tiny_perfect_or_unresolved_samples():
    small = [row(i) for i in range(10)]
    assert qualified(threshold_curve(small, np.ones(len(small)))) is None
    high = [row(i) for i in range(180)]
    assert qualified(threshold_curve(high, np.ones(len(high)))) == .50
    gap = [replace(sample, labels=(1, None, 1, 1)) for sample in high]
    assert qualified(threshold_curve(gap, np.ones(len(gap)))) is None
    assert lower_bound(0, 30) == 0


def test_staged_model_conditions_each_fit_and_refuses_unsupported_stage():
    rng = np.random.default_rng(90277)
    labels = rng.integers(0, 2, size=(1500, 4))
    rows = [row(i, tuple(y)) for i, y in enumerate(labels)]
    staged = fit(rows, "book_staged")
    assert len(staged) == 4
    probability = predict(rows, "book_staged", staged)
    assert np.isfinite(probability).all() and np.all((0 <= probability) & (probability <= 1))
    assert fit([row(i, (1, None, 1, 1)) for i in range(100)], "book_staged") is None


def test_calibration_requires_support_and_keeps_monotone_bound_probabilities():
    rows = [row(i, (1, 1, 1, int(i >= 100))) for i in range(200)]
    scores = np.linspace(0, 1, len(rows))
    assert calibrator(rows[:10], scores[:10]) is None
    estimate = apply_calibration(scores, calibrator(rows, scores))
    assert estimate[0] == 0 and estimate[-1] == 1 and np.all(np.diff(estimate) >= 0)
