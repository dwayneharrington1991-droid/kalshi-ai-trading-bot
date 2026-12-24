"""Advance forecasting guard tests. Synthetic only; a score is produced only when held-out data is eligible."""
import numpy as np
import research_road90_advance as A
import research_road90_onset_model as OM


def test_no_eligible_holdout_means_awaiting_data_and_no_scores():
    out = A.evaluate_advance(False, None, None)
    assert out["status"] == "awaiting_data" and out["scores"] is None


def test_unfitted_model_is_refused_even_with_data():
    out = A.evaluate_advance(True, {10: (np.zeros((150, 5)), np.zeros(150))}, None)
    assert out["status"] == "refused"


def test_small_holdout_per_horizon_is_insufficient_not_scored():
    rng = np.random.default_rng(0)
    m = OM.OnsetModel(epochs=20).fit(rng.normal(size=(120, 5)), (rng.uniform(size=120) > 0.5).astype(float))
    out = A.evaluate_advance(True, {10: (rng.normal(size=(30, 5)), (rng.uniform(size=30) > 0.5).astype(float))}, m)
    assert out["status"] == "scored" and out["scores"][10]["status"] == "insufficient"
    assert "brier" not in out["scores"][10]


def test_scored_output_is_labelled_not_an_edge():
    rng = np.random.default_rng(1)
    m = OM.OnsetModel(epochs=20).fit(rng.normal(size=(120, 5)), (rng.uniform(size=120) > 0.5).astype(float))
    hold = {h: (rng.normal(size=(150, 5)), (rng.uniform(size=150) > 0.5).astype(float)) for h in A.HORIZONS}
    out = A.evaluate_advance(True, hold, m)
    assert out["status"] == "scored" and "not a validated predictive edge" in out["claim"]
