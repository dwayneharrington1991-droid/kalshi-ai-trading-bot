"""Venue predictive test helpers (90225): causality of features and target construction on synthetic trades."""
import numpy as np
import research_road90_venue_pred as VP


def _bars(n=400, seed=1, future_shock=False):
    rng = np.random.default_rng(seed)
    p = 100 + np.cumsum(rng.normal(0, 0.01, n))
    b = rng.uniform(0, 1, n); s = rng.uniform(0, 1, n); c = rng.integers(1, 5, n).astype(float)
    if future_shock:
        p = p.copy(); b = b.copy(); s = s.copy()
        p[300:] += 50.0; b[300:] += 100.0
    return {"start": 0, "buy": b, "sell": s, "count": c, "price": p}


def test_features_are_causal():
    base = _bars(); alt = _bars(future_shock=True)
    for t in [100, 200, 299]:
        assert np.allclose(VP.features_at(base, t), VP.features_at(alt, t)), t


def test_target_excludes_zero_moves_and_day_end():
    bars = _bars(n=300, seed=3)
    X, y, T = VP.dataset(bars, 5)
    assert len(X) > 0 and set(np.unique(y)) <= {0, 1}
    assert T.max() < 300 - max(VP.HORIZONS)


def test_bootstrap_interval_contains_zero_for_identical_models():
    ok = np.array([1, 0, 1, 1, 0, 1, 0, 1] * 50)
    m, lo, hi = VP.block_bootstrap_diff(ok, ok, np.arange(400))
    assert m == 0.0 and lo <= 0.0 <= hi
