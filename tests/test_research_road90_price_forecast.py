"""Contract-price forecast record tests (R90-210). Synthetic adapter outputs; no predictive claim."""
import pytest
import research_road90_price_forecast as PF

D = "d" * 64


def adapter(model="tirex", steps=10, median=0.4, quant=None):
    # adapter layout: one row per step, quantile levels inside the row
    q = quant if quant is not None else [[0.3, 0.4, 0.5] for _ in range(steps)]
    return {"model": model, "abstain": False, "abstain_reason": None, "horizon": steps,
            "median": [median] * steps, "quantiles": q}


def rec(out, horizon_s=10.0, step_s=1.0):
    return PF.to_record(out, market_ticker="KXBTC15M-T", side="yes", decision_t=100.0, horizon_s=horizon_s,
                        step_s=step_s, model_digest=D)


def test_valid_path_is_a_contract_price_record_not_a_probability():
    r = rec(adapter())
    assert r["kind"] == "CONTRACT_PRICE_FORECAST" and r["abstain"] is False
    assert "probability" not in r and r["research_only"] is True and r["alert"] is False


def test_horizon_over_native_limit_abstains_without_chunking():
    r = rec(adapter(model="tirex", steps=10), horizon_s=100.0, step_s=1.0)   # 100 steps > TiRex 64
    assert r["abstain"] is True and r["abstain_reason"] == "horizon_over_native_limit"
    assert r["median"] is None


def test_adapter_abstention_is_carried_through_with_its_reason():
    out = {"model": "tirex", "abstain": True, "abstain_reason": "context_too_short:10<64", "horizon": 10}
    r = rec(out)
    assert r["abstain"] is True and r["abstain_reason"] == "context_too_short:10<64"


def test_price_outside_dollar_range_is_refused():
    with pytest.raises(PF.PriceForecastRefused):
        rec(adapter(median=1.2))


def test_decreasing_quantiles_are_refused():
    with pytest.raises(PF.PriceForecastRefused):
        rec(adapter(quant=[[0.5, 0.4, 0.3] for _ in range(10)]))


def test_unknown_model_and_bad_side_are_refused():
    with pytest.raises(PF.PriceForecastRefused):
        rec(adapter(model="mystery"))
    with pytest.raises(PF.PriceForecastRefused):
        PF.to_record(adapter(), market_ticker="x", side="up", decision_t=1.0, horizon_s=10.0, step_s=1.0,
                     model_digest=D)


def test_steps_are_derived_from_horizon_and_cadence():
    r = rec(adapter(steps=10), horizon_s=10.0, step_s=2.0)
    assert r["steps"] == 5 and len(r["median"]) == 5


def test_chronos_bolt_records_are_accepted_and_limited_to_64_steps():
    ok = rec(adapter(model="chronos_bolt", steps=10))
    assert ok["abstain"] is False and ok["model"] == "chronos_bolt"
    over = rec(adapter(model="chronos_bolt", steps=10), horizon_s=100.0, step_s=1.0)
    assert over["abstain"] is True and over["abstain_reason"] == "horizon_over_native_limit"


def test_fractional_native_step_abstains_and_never_rounds_into_the_future():
    result = rec(adapter(), horizon_s=5., step_s=2.)
    assert result["abstain_reason"] == "horizon_not_aligned_to_cadence"
    assert result["steps"] is None and result["median"] is None


def test_nonfinite_forecast_clock_is_refused():
    with pytest.raises(PF.PriceForecastRefused, match="finite"):
        rec(adapter(), horizon_s=float("inf"))
