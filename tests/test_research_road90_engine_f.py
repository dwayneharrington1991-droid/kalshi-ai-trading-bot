"""Tests for the Engine F adapter: always abstains until a rule is registered."""
import pytest
import research_road90_engine_f as F
import research_road90_engine_interface as EI


def test_every_output_abstains_with_reason_and_no_probability():
    out = F.emit("KXBTC15M-TEST", 1000.0, {"range_position": 0.4})
    out.validate()
    assert out.abstain is True and out.abstain_reason == "no_registered_forecast_rule"
    assert out.probability is None and out.model_digest is None


def test_emitted_before_decision_is_refused():
    with pytest.raises(EI.InterfaceError):
        F.emit("KXBTC15M-TEST", 1000.0, {}, emitted_at=999.0)
