import hashlib
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_road90_engine_c as engine  # noqa: E402


def test_phase_labels_mask_missing_horizon_and_keep_pre_decision_depth(monkeypatch):
    rows = [{"t": t, "ua": .34, "ub": value, "uas": 1, "ubs": 1, "quote_age": 0}
            for t, value in [(60, .29), (90, .31), (334, .31), (335, .33), (394, .37)]]
    times = [r["t"] for r in rows]
    sample = {"ask": .34, "side": "UP", "opened": 900, "decision": 90, "ticker": "A",
              "features": {"spread": .03}}
    monkeypatch.setattr(engine, "opportunities", lambda m, d: iter([(sample, rows, times, 1., None)]))
    depth_calls = []

    def depth(*args, W):
        depth_calls.append(args[-1])
        return np.ones((W, 10, 5), np.float32)

    monkeypatch.setattr(engine, "tensor_at", depth)
    examples = engine.build_examples([{}], (), 5, 30)
    assert depth_calls == [990]
    assert examples.tensors.shape == (1, 30, 10, 5)
    assert examples.labels[0, 0] == 1 and np.isnan(examples.labels[0, 1])
    assert examples.counts["eligible"] == 1 and examples.counts["300_observed"] == 0


def test_depth_snapshot_swap_during_load_is_rejected(tmp_path, monkeypatch):
    path = tmp_path / "source.sqlite"
    path.write_bytes(b"original")

    def swap(*args):
        # Overwrite in place: renaming over a file that is open for reading is refused on Windows
        # (WinError 5) before the digest check runs, so the rename variant tested Windows file
        # locking rather than the verification. In-place writes change the digest on every platform.
        path.write_bytes(b"replacement")

    monkeypatch.setattr(engine, "load_levels", swap)
    with pytest.raises(ValueError, match="changed during read"):
        engine.verified_depth(path, hashlib.sha256(b"original").hexdigest(), "coinbase", (0, 1))


def miniature(open_times, group):
    n = len(open_times)
    rng = np.random.default_rng(25)
    x = rng.normal(size=(n, 30, 10, 5)).astype(np.float32)
    quote = rng.random((n, 7)).astype(np.float32)
    labels = np.asarray([(i % 2, 1 - i % 2) for i in range(n)], dtype=np.float32)
    labels[0, 1] = np.nan
    metadata = [{"ticker": f"{group}{i}", "open": t, "ask": .33 if i % 2 else .40, "momentum": 0.}
                for i, t in enumerate(open_times)]
    return engine.Examples(x, quote, labels, metadata, {"eligible": n})


@pytest.mark.parametrize("name", ("deeplob_lite", "tlob_lite", "causal_tcn", "lit_lite", "lobert_lite",
                                  "gated_gru", "causal_attn"))
def test_existing_encoder_trains_both_horizons_with_missing_label(name):
    pytest.importorskip("torch")
    fit = miniature(range(0, 9000, 900), "fit")
    assessment = miniature(range(9900, 13500, 900), "assessment")
    center, scale = engine.moments(fit.tensors)
    p, parameters = engine.cpu_train(name, fit, assessment, center, scale, 1)
    assert parameters > 0 and p.shape == (len(assessment.labels), 2)
    assert np.all((0 < p) & (p < 1))


def test_compare_purges_entire_boundary_market_and_reports_matched_price_bands(monkeypatch):
    monkeypatch.setattr(engine, "MIN_MARKETS", 3)
    fit = miniature(range(0, 5400, 900), "fit")
    assess = miniature(range(5400, 9000, 900), "assessment")

    def forecasts(name, eligible, assessed, *args):
        assert len(eligible.metadata) == 5
        assert max(r["open"] + 900 for r in eligible.metadata) < 5400
        return np.full(assessed.labels.shape, .55), 100

    monkeypatch.setattr(engine, "cpu_train", forecasts)
    result = engine.compare(fit, assess, ["gated_gru"], 1)
    assert result["fit_counts"]["embargoed_rows"] == 1
    for horizon in engine.HORIZONS:
        band = result["horizons"][horizon]["30-35"]
        assert band["eligible_paired_rows"] == 2
        assert band["metrics"]["quote_logistic"]["rows"] == band["metrics"]["gated_gru"]["rows"]


def test_engine_c_gross_targets_share_the_existing_competing_exit_labels(monkeypatch):
    sample = {"ask": .40, "side": "UP", "opened": 900, "decision": 90, "ticker": "A",
              "features": {"spread": .03}}
    monkeypatch.setattr(engine, "opportunities", lambda m, d: iter([(sample, [], [], 1., None)]))
    monkeypatch.setattr(engine, "asof_quote", lambda *args: None)
    monkeypatch.setattr(engine, "tensor_at", lambda *args, W: np.ones((W, 10, 5), np.float32))
    calls = []

    def executable(*args):
        calls.append(args[4])
        return {"gross_hit_20c": 1, "gross_hit_30c": 0}, "observed", 900, {}

    monkeypatch.setattr(engine, "label_paths", executable)
    tasks = ((180, 20), (180, 30), (180, 40), (300, 30))
    generated = engine.build_examples([{}], (), 5, 30, tasks)
    assert calls == [180, 300]
    np.testing.assert_allclose(generated.labels, [[1, 0, np.nan, 0]], equal_nan=True)


def test_cpu_encoder_handles_one_supported_large_movement_task():
    pytest.importorskip("torch")
    data = miniature(range(0, 5400, 900), "fit")
    evaluation = miniature(range(7200, 9900, 900), "assessment")
    data.labels = data.labels[:, :1]
    center, scale = engine.moments(data.tensors)
    p, _ = engine.cpu_train("gated_gru", data, evaluation, center, scale, 1)
    assert p.shape == (len(evaluation.labels), 1)


def test_vectorized_masked_loss_matches_each_task_and_excludes_unknown_gradient():
    torch = pytest.importorskip("torch")
    p = torch.tensor([[.45, .2], [0., 1.]], requires_grad=True)
    y = torch.tensor([[1., float("nan")], [0., 1.]])
    count = torch.tensor([2., 1.])
    masked = engine.masked_objective(p, y, count, None)
    expected = (torch.nn.functional.binary_cross_entropy_with_logits(p[:, 0], y[:, 0])
                + torch.nn.functional.binary_cross_entropy_with_logits(p[1:, 1], y[1:, 1]))
    assert torch.allclose(masked, expected)
    masked.backward()
    assert p.grad[0, 1] == 0


@pytest.mark.parametrize("variant", ("robust_norm", "rare_hit_weighted"))
def test_existing_engine_c_robust_and_weighted_ablations_are_finite(variant):
    pytest.importorskip("torch")
    data = miniature(range(0, 9000, 900), "fit")
    assess = miniature(range(9900, 14400, 900), "assessment")
    center, scale = engine.robust_moments(data.tensors) if variant == "robust_norm" else engine.moments(data.tensors)
    probability, _ = engine.cpu_train("gated_gru", data, assess, center, scale, 1, variant=variant)
    assert probability.shape == assess.labels.shape and np.isfinite(probability).all()
