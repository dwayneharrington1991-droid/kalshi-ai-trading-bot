"""Engine C adapter: real saved checkpoints, real dev-bundle reference window (top-of-book development variant)."""
import pytest
import research_road90_engine_c_adapter as CA
import research_road90_topbook_train as T
import research_road90_engine_interface as I
from research_road90_local_resources import requires_dev_bundle

ARCHS = ("deeplob_lite", "tlob_lite", "causal_tcn", "lit_lite", "lobert_lite", "gated_gru", "causal_attn")


@pytest.fixture(scope="module")
def manifest():
    return CA.load_manifest()


@pytest.fixture(scope="module")
def series():
    return T.series_by_market(T.B.BUNDLE)


@pytest.mark.parametrize("name", ARCHS)
@requires_dev_bundle
def test_real_reference_window_reproduces_training_output_and_validates(name, manifest, series):
    pred, meta, fp = CA.load_predictor(name, manifest)
    st = series[meta["reference_ticker"]]
    out = CA.emit(pred, meta, fp, st, meta["reference_ticker"], "yes", meta["reference_t"],
                  emitted_at=meta["reference_t"] + 0.1)
    assert out.abstain is False
    assert abs(out.probability - meta["reference_prob"]) <= 1e-6
    assert out.model_digest == meta["file_sha256"]
    assert out.engine_version.startswith(CA.SCOPE)


def test_stale_book_abstains_with_reason(manifest, series):
    name = "gated_gru"
    pred, meta, fp = CA.load_predictor(name, manifest)
    st = series[meta["reference_ticker"]]
    late_t = st[-1][0] + 1000.0  # far beyond the last observed state
    out = CA.emit(pred, meta, fp, st, meta["reference_ticker"], "yes", late_t, emitted_at=late_t + 0.1)
    assert out.abstain and out.probability is None and out.abstain_reason == "no_fresh_state"


def test_tampered_checkpoint_digest_is_refused(manifest, tmp_path, monkeypatch):
    monkeypatch.setattr(CA, "CKPT_DIR", tmp_path)
    (tmp_path / "gated_gru.pt").write_bytes(b"not a checkpoint")
    with pytest.raises(I.InterfaceError, match="does not match the manifest digest"):
        CA.load_predictor("gated_gru", manifest)
