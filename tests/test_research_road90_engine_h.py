"""Tests for Engine H (minute-10 Kalshi-mid rule). Synthetic rows only."""
import pytest
import research_road90_engine_h as H
import research_road90_engine_interface as EI


def _row(**kw):
    base = dict(ticker="KXBTC15M-TEST", ts=1000.0, p_up_kalshi=0.62, minute_s=601.0)
    base.update(kw)
    return base


def test_probability_is_the_kalshi_mid_and_side_is_yes_up():
    out = H.emit(_row())
    assert out.probability == 0.62 and out.side == "yes" and out.engine_id == "H" and out.abstain is False


def test_output_validates_and_has_no_fitted_model_digest():
    out = H.emit(_row())
    out.validate()
    assert out.model_digest is None and out.engine_version == H.ENGINE_VERSION


def test_missing_mid_abstains_with_reason():
    out = H.emit(_row(p_up_kalshi=None))
    assert out.abstain is True and out.abstain_reason == "no_kalshi_mid" and out.probability is None


@pytest.mark.parametrize("minute", [599.0, 661.0, None])
def test_outside_minute_10_window_abstains(minute):
    out = H.emit(_row(minute_s=minute))
    assert out.abstain is True and out.abstain_reason == "outside_minute_10_window"


def test_emitted_before_decision_is_refused_by_the_interface():
    with pytest.raises(EI.InterfaceError):
        H.emit(_row(), emitted_at=999.0)


def test_mid_is_not_a_fitted_forecast_claims_nothing_beyond_the_quote():
    out = H.emit(_row())
    assert "fit" not in out.engine_version.lower() and out.model_digest is None
