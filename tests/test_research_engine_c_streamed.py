import json
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_engine_c as legacy  # noqa: E402
import research_engine_c_streamed as streamed  # noqa: E402
from research_sledgehammer_cohort import Registry  # noqa: E402


def test_mapped_tensor_checksum_shape_and_cleanup(tmp_path):
    plan = Registry("digest", {"fit": (0, 100)}, 0)
    archive = tmp_path / "test.npz"
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    meta = {"schema": "engine-c-executable.v1", "registry_sha256": plan.digest, "phase": "fit", "window": 20}
    X = np.zeros((30, 20, 10, 5), dtype=np.float32)
    np.savez_compressed(archive, metadata=json.dumps(meta), sequence=X, t=np.arange(30),
                        ticker=np.arange(30).astype(str), side=np.full(30, "UP"), bid=np.full(30, .3),
                        future_bid=np.full(30, .4), bid_rise=np.full(30, True))
    with streamed.cohort(archive, streamed.sha(archive), plan, "fit", scratch) as data:
        assert isinstance(data[1], np.memmap)
        np.testing.assert_equal(data[1], X)
    assert not list(scratch.iterdir())
    with pytest.raises(ValueError, match="checksum"):
        with streamed.cohort(archive, "wrong", plan, "fit", scratch):
            pytest.fail("corrupt archive opened")


def test_streamed_batch_model_matches_eager_training_with_same_order(tmp_path):
    pytest.importorskip("torch")
    rng = np.random.default_rng(42)
    fit = rng.normal(size=(144, 20, 10, 5)).astype(np.float32)
    cal = rng.normal(size=(32, 20, 10, 5)).astype(np.float32)
    labels = np.arange(len(fit)) % 2 == 0
    center, scale = streamed.moments(fit)
    expected, count = legacy.train_eval("gated_gru", fit, labels, cal, None, epochs=2)
    path = tmp_path / "weights.npz"
    observed, streamed_count = streamed.train_eval("gated_gru", fit, labels, cal, center, scale, epochs=2, state_out=path)
    np.testing.assert_allclose(streamed.predict_saved("gated_gru", path, streamed.sha(path), cal),
                               observed, atol=1e-6, rtol=1e-5)
    assert streamed_count == count
    np.testing.assert_allclose(observed, expected, atol=1e-6, rtol=1e-5)


def test_completed_architecture_is_reused_only_with_its_exact_weight_bytes(tmp_path, monkeypatch):
    pytest.importorskip("torch")
    if sys.platform != "win32":
        tmp_path.chmod(0o700)
    rng = np.random.default_rng(123)
    meta = {"window": 20, "delay": 5, "horizon": 120, "venue": "coinbase"}
    truth = np.arange(30) % 2 == 0

    def sample(prefix):
        features = rng.normal(size=(30, 20, 10, 5)).astype(np.float32)
        features[..., 1] = abs(features[..., 1])
        features[..., 3] = abs(features[..., 3])
        return meta, features, np.full(30, .35), truth, {f"{prefix}{i}" for i in range(30)}

    fit, cal = sample("fit"), sample("cal")
    monkeypatch.setattr(streamed, "build_models", lambda window: {"gated_gru": legacy.build_models(window)["gated_gru"]})
    first = streamed.compare(fit, cal, tmp_path, {"registry": "test"})
    monkeypatch.setattr(streamed, "train_eval", lambda *_, **kw: pytest.fail("completed model was retrained"))
    assert first == streamed.compare(fit, cal, tmp_path, {"registry": "test"})
    (tmp_path / "gated_gru.npz").write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="checkpoint"):
        streamed.compare(fit, cal, tmp_path, {"registry": "test"})
