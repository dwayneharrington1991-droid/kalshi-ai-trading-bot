"""Mechanics tests for the onset model. Synthetic data with a planted signal; NOT evidence of predictive skill."""
import numpy as np
import pytest
import research_road90_onset_model as M


def _samples(asks, depth=50.0, step=1.0):
    times = [i * step for i in range(len(asks))]
    return {"times": times, "ask": list(asks), "depth": [depth] * len(asks)}


def test_features_are_causal_and_ignore_future_samples():
    base = _samples([0.40 + 0.001 * i for i in range(30)])
    f1 = M.features(base, 20.0)
    changed = dict(base)
    changed["ask"] = base["ask"][:21] + [0.99] * (len(base["ask"]) - 21)
    f2 = M.features(changed, 20.0)
    assert f1 == f2


def test_features_abstain_without_history():
    assert M.features(_samples([0.4, 0.41]), 1.0) is None


def test_split_refuses_unsorted_markets():
    with pytest.raises(ValueError):
        M.chronological_split(["m3", "m1", "m2"])


def test_split_is_contiguous_in_time_order():
    tr, va, te = M.chronological_split([f"m{i:02d}" for i in range(10)])
    assert tr == [f"m{i:02d}" for i in range(6)] and va == ["m06", "m07"] and te == ["m08", "m09"]


def test_fit_refuses_missing_or_non_binary_labels():
    with pytest.raises(ValueError):
        M.OnsetModel().fit(np.zeros((0, 5)), np.zeros(0))
    with pytest.raises(ValueError):
        M.OnsetModel().fit(np.zeros((3, 5)), np.array([0.0, 2.0, 1.0]))


def test_predict_before_fit_is_refused():
    with pytest.raises(RuntimeError):
        M.OnsetModel().predict_proba(np.zeros((1, 5)))


def test_mechanics_learn_a_planted_signal_on_synthetic_data_only():
    rng = np.random.default_rng(7)
    X = rng.normal(size=(2000, 5))
    logit = 2.0 * X[:, 1] - 1.5 * X[:, 3]        # planted: rising 5 s change and fallen 15 s change
    y = (rng.uniform(size=2000) < 1 / (1 + np.exp(-logit))).astype(float)
    tr, te = slice(0, 1400), slice(1400, 2000)
    m = M.OnsetModel(epochs=800).fit(X[tr], y[tr])
    p = m.predict_proba(X[te])
    base = np.full(600, y[tr].mean())
    assert M.brier(p, y[te]) < M.brier(base, y[te])


def test_digest_is_a_sha256_and_changes_with_weights():
    rng = np.random.default_rng(1)
    X = rng.normal(size=(200, 5)); y = (rng.uniform(size=200) > 0.5).astype(float)
    a = M.OnsetModel(epochs=50).fit(X, y)
    d1 = a.digest()
    a.w = a.w + 0.1
    assert len(d1) == 64 and d1 != a.digest()
