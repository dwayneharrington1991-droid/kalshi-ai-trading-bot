import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_engine_c as ec  # noqa: E402


def test_tensor_at_uses_only_snapshots_at_or_before_each_second():
    ts = np.arange(101, dtype=float)
    mids = 60_000 * np.exp(np.arange(101) * 1e-5)
    levels = np.ones((101, ec.N_LEVELS, 4), dtype=np.float32)
    levels[-1] *= 1000

    x = ec.tensor_at(ts, mids, levels, 99.5, W=10)

    assert x.shape == (10, ec.N_LEVELS, 5)
    assert np.isfinite(x).all()
    assert x[-1, 0, 1] == pytest.approx(np.log1p(1))
    ts_with_gap = np.r_[np.arange(91, dtype=float), np.arange(94, 101, dtype=float)]
    assert ec.tensor_at(ts_with_gap, mids[:98], levels[:98], 100, W=10) is None


def test_lit_and_lobert_are_small_and_return_one_logit_per_sample():
    torch = pytest.importorskip("torch")
    models = ec.build_models(20)
    x = torch.randn(3, 20, ec.N_LEVELS, 5)

    for name in ("lit_lite", "lobert_lite"):
        model = models[name]()
        assert sum(p.numel() for p in model.parameters()) < 100_000
        assert model(x).shape == (3,)


def test_lobert_temporal_encoder_does_not_use_future_tokens():
    torch = pytest.importorskip("torch")
    model = ec.build_models(20)["lobert_lite"]().eval()
    x = torch.randn(1, 20, ec.N_LEVELS, 5)
    changed = x.clone()
    changed[:, 10:] += 100

    with torch.no_grad():
        prefix = model.encode(x)[:, :10]
        changed_prefix = model.encode(changed)[:, :10]

    torch.testing.assert_close(prefix, changed_prefix, rtol=0, atol=1e-6)


def test_score_reports_accuracy_and_brier_on_given_probabilities():
    result = ec.score(np.array([0.9, 0.2, 0.6]), np.array([1.0, 0.0, 0.0]))

    assert result["n"] == 3
    assert result["accuracy_all"] == pytest.approx(2 / 3, abs=1e-3)
    assert result["brier"] == pytest.approx((0.01 + 0.04 + 0.36) / 3, abs=1e-4)
