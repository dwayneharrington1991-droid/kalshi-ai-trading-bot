"""Engine B adapter tests with the real toxicity model file. Feature values are synthetic (software correctness only)."""
import math
import pytest
import research_road90_engine_b as B
import research_road90_engine_interface as I
import export_orderflow_records as X


@pytest.fixture(scope="module")
def model():
    return B.load_model()


def _feats(**kw):
    base = {f: None for f in B.FEATURES}
    base.update(kw)
    return base


def test_score_matches_hand_computation(model):
    f = _feats(cb_vpin300=0.2, cb_vpin60=-0.1)
    xs = [0.2, 0.0, -0.1, 0.0]
    flags = [0.0, 1.0, 0.0, 1.0]
    x = xs + flags
    z = sum(((xi - mi) / si) * wi for xi, mi, si, wi in zip(x, model["mu"], model["sd"], model["w"])) + model["b"]
    assert math.isclose(B.score(model, f), 1 / (1 + math.exp(-z)), rel_tol=1e-12)


def test_stale_flow_inputs_abstain(model):
    t = 1000.0
    out = B.emit(model, _feats(cb_vpin60=0.1), "KXBTC15M-TEST", "yes", decision_t=t, emitted_at=t + 0.1,
                 newest_flow_row_t=t - X.MAX_ROW_AGE_S - 0.5)
    assert out.abstain and out.abstain_reason == "stale_flow_inputs" and out.probability is None


def test_fresh_inputs_emit_a_probability(model):
    t = 1000.0
    out = B.emit(model, _feats(cb_vpin60=0.1, kr_vpin300=-0.2), "KXBTC15M-TEST", "yes", decision_t=t,
                 emitted_at=t + 0.1, newest_flow_row_t=t - 0.5)
    assert out.abstain is False and 0.0 <= out.probability <= 1.0
    assert out.engine_id == "B" and out.model_digest == B.MODEL_SHA256


def test_all_missing_abstains_with_reason(model):
    t = 1000.0
    out = B.emit(model, _feats(), "KXBTC15M-TEST", "yes", decision_t=t, emitted_at=t + 0.1, newest_flow_row_t=t - 0.5)
    assert out.abstain and out.abstain_reason == "all_flow_features_missing"


def test_staleness_threshold_is_the_exports_constant():
    assert B.X.MAX_ROW_AGE_S == X.MAX_ROW_AGE_S == 2.0


def test_tampered_model_is_refused(tmp_path):
    p = tmp_path / "t.json"
    p.write_text('{"features": []}', encoding="utf-8")
    with pytest.raises(I.InterfaceError, match="does not match the pinned digest"):
        B.load_model(p)


def test_pin_equals_the_production_recorder_constant():
    scalp_opportunity = pytest.importorskip("scalp_opportunity")
    assert B.MODEL_SHA256 == scalp_opportunity.MODEL_SHA
    assert B.file_digest(B.MODEL) == scalp_opportunity.MODEL_SHA
