"""Engine K adapter tests (tests only, per R90-120). Synthetic samples; no predictive claim."""
import pytest
import research_road90_engine_k as K
import research_road90_anticipation as A


def _fake_detect(fired, cls_now=0.30):
    return lambda samples, t, close_t, h, side: {"fired": fired, "horizon_s": h, "side": side}


def test_output_never_carries_a_probability(monkeypatch):
    monkeypatch.setattr(A, "detect_horizon", _fake_detect(True))
    out = K.emit_k({}, 100.0, 120.0, 10, "UP")
    assert out["probability"] is None and out["output_type"] == "rule_fire_flag"


def test_not_fired_reports_false_with_no_class(monkeypatch):
    monkeypatch.setattr(A, "detect_horizon", _fake_detect(False))
    out = K.emit_k({}, 100.0, 120.0, 10, "UP")
    assert out["fired"] is False and out["class"] is None


def test_fired_class_and_split_status_are_passed_through_as_proposed(monkeypatch):
    def fake(samples, t, close_t, h, side):
        return {"fired": True, "class": "anticipated", "split_status": "PROPOSED, NOT CONFIRMED"}
    monkeypatch.setattr(A, "detect_horizon", fake)
    out = K.emit_k({}, 100.0, 120.0, 15, "DOWN")
    assert out["class"] == "anticipated" and out["split_status"] == "PROPOSED, NOT CONFIRMED"
    assert out["horizon_s"] == 15 and out["side"] == "DOWN"


def test_horizon_outside_the_registered_set_is_refused():
    with pytest.raises(ValueError):
        K.emit_k({"times": [], "ask": []}, 100.0, 120.0, 7, "UP")
