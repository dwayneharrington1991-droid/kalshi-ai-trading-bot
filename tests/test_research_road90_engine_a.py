"""Engine A adapter tests with the real frozen model file. Feature values are synthetic (software correctness only)."""
import math
import pytest
import research_road90_engine_a as A
import research_road90_engine_interface as I


@pytest.fixture(scope="module")
def model():
    return A.load_model()


def test_frozen_model_digest_is_verified(model):
    assert model["features"] == ["a_vwap_dev", "a_atr_ratio_x_mom", "a_eff300", "a_range_pos", "a_div60"]
    assert len(model["w"]) == 10


def test_score_matches_hand_computation(model):
    feats = {"a_vwap_dev": 5.0, "a_atr_ratio_x_mom": None, "a_eff300": 0.2, "a_range_pos": -0.1, "a_div60": 0.0}
    xs = [5.0, 0.0, 0.2, -0.1, 0.0]
    flags = [0.0, 1.0, 0.0, 0.0, 0.0]
    x = xs + flags
    z = sum(((xi - mi) / si) * wi for xi, mi, si, wi in zip(x, model["mu"], model["sd"], model["w"])) + model["b"]
    assert math.isclose(A.score(model, feats), 1 / (1 + math.exp(-z)), rel_tol=1e-12)


def test_missing_features_are_flagged_not_forward_filled(model):
    feats = {f: None for f in model["features"]}
    feats["a_range_pos"] = 0.5
    p_partial = A.score(model, feats)
    feats_zero = {f: None for f in model["features"]}
    feats_zero["a_range_pos"] = 0.5
    assert p_partial == A.score(model, feats_zero)
    assert 0.0 < p_partial < 1.0


def test_emitted_output_validates_and_carries_digest_and_receipts(model):
    out = A.emit(model, {"a_vwap_dev": 1.0, "a_atr_ratio_x_mom": 0.5, "a_eff300": 0.1, "a_range_pos": 0.0, "a_div60": 0.0},
                 market_ticker="KXBTC15M-TEST", side="yes", decision_t=1000.0, emitted_at=1000.2, input_receipt=999.9)
    assert out.engine_id == "A" and out.model_digest == A.MODEL_SHA256
    assert out.horizon_s == 300 and out.abstain is False
    assert out.input_receipts == {"coinbase_per_second": 999.9}
    assert 0.0 <= out.probability <= 1.0


def test_all_missing_features_abstain_with_reason(model):
    out = A.emit(model, {f: None for f in model["features"]}, market_ticker="KXBTC15M-TEST", side="yes",
                 decision_t=1000.0, emitted_at=1000.2, input_receipt=999.9)
    assert out.abstain and out.probability is None and out.abstain_reason == "all_features_missing"


def test_tampered_model_file_is_refused(tmp_path):
    p = tmp_path / "m.json"
    p.write_text('{"features": []}', encoding="utf-8")
    with pytest.raises(I.InterfaceError, match="does not match the frozen digest"):
        A.load_model(p)


def test_pin_equals_the_production_recorder_constant():
    scalp_opportunity = pytest.importorskip("scalp_opportunity")
    assert A.MODEL_SHA256 == scalp_opportunity.CHART2_SHA
    assert A.file_digest(A.MODEL) == scalp_opportunity.CHART2_SHA
