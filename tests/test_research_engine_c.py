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


def test_horizon_labels_reject_stale_and_post_horizon_snapshots():
    ds = np.array([0., 8., 10., 15., 21.])
    mids = np.array([100., 101., 102., 105., 88.])
    assert ec.mid_direction(ds, mids, 10., 6.) == 1.
    assert ec.mid_direction(ds, mids, 10., 10.) is None
    assert ec.mid_direction(ds, mids, 10., 11.) == 0.


def test_engine_c_refuses_known_master_v0_and_december_forward_windows():
    for start, end in (("2026-12-05T07:00:00Z", "2026-12-05T08:00:00Z"),
                       ("2026-12-04T00:00:00Z", "2026-12-05T00:00:00Z")):
        with pytest.raises(ValueError, match="protected forward"):
            ec.cohort_range(start, end)
    lo, hi = ec.cohort_range("2026-12-01T00:00:00Z", "2026-12-01T01:00:00Z")
    assert hi - lo == 3600


@pytest.mark.parametrize("name", ["causal_attn", "gated_gru"])
def test_compact_encoders_are_causal_and_restore_exact_outputs(name):
    torch = pytest.importorskip("torch")
    model_type = ec.build_models(20)[name]
    model = model_type().eval()
    restored = model_type().eval()
    restored.load_state_dict(model.state_dict())
    original = torch.randn(2, 20, ec.N_LEVELS, 5)
    changed = original.clone()
    changed[:, 10:] += 100
    with torch.inference_mode():
        torch.testing.assert_close(model.encode(original)[:, :10], model.encode(changed)[:, :10])
        torch.testing.assert_close(model(original), restored(original), rtol=0, atol=0)
    assert sum(p.numel() for p in model.parameters()) < 5_000


def test_executable_loader_rejects_future_and_conflicting_labels(tmp_path):
    import hashlib
    import json
    import research_engine_c_executable as executable
    from research_sledgehammer_cohort import Registry

    plan = Registry("registered", {"fit": (0, 900)}, -1.)
    metadata = json.dumps({"schema": "engine-c-executable.v1", "registry_sha256": plan.digest,
                           "phase": "fit", "window": 20})
    n = 30
    path = tmp_path / "examples.npz"
    values = dict(metadata=metadata, sequence=np.zeros((n, 20, 10, 5)), ticker=np.arange(n).astype(str),
                  t=np.arange(n), side=np.full(n, "UP"), bid=np.full(n, .4),
                  future_bid=np.full(n, .5), bid_rise=np.full(n, True))

    def load():
        np.savez(path, **values)
        return executable.load(path, hashlib.sha256(path.read_bytes()).hexdigest(), plan, "fit")

    assert len(load()[4]) == n
    values["bid_rise"][0] = False
    with pytest.raises(ValueError, match="labels"):
        load()
    values["bid_rise"][0] = True
    values["t"][-1] = 900
    with pytest.raises(ValueError, match="point-in-time"):
        load()
