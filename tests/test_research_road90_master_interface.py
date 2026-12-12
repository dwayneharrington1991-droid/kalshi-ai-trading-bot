"""MASTER matched-target interface tests (R90-207). Synthetic values only; no predictive claim."""
import pytest
import research_road90_engine_interface as I
import research_road90_master_interface as MI

D = "d" * 64
T = 100.0


def out(engine, p, *, horizon=300, version="v1", digest=D, outcome_receipt=99.5, abstain=False, reason=None):
    kw = dict(engine_id=engine, engine_version=version, model_digest=digest, market_ticker="KXBTC15M-T", side="yes",
              decision_t=T, emitted_at=T, input_receipts={"x": outcome_receipt}, horizon_s=horizon)
    if abstain:
        return I.make(**kw, probability=None, abstain=True, abstain_reason=reason or "stale_quote")
    return I.make(**kw, probability=p)


def reg(fitted_end=50.0, bindings=None, weights=None):
    b = bindings if bindings is not None else {"A": ("v1", D, "reversal_contract_price"),
                                               "B": ("v1", D, "reversal_contract_price")}
    w = weights if weights is not None else {"A": 1.0, "B": 1.0}
    return {"weights": w, "outcome_bindings": b, "fitted_on_end_t": fitted_end}


def test_no_registration_abstains_and_never_invents_weights():
    r = MI.forecast([out("A", 0.6), out("B", 0.6)], decision_t=T, emitted_at=T,
                    outcome="reversal_contract_price", horizon_s=300, registration=None, scored_start_t=60.0)
    assert r.abstain is True and r.probability is None
    assert r.abstain_reason == "no_fitted_weights"
    assert r.engine_id == "MASTER"


def test_weights_fitted_on_scored_period_are_refused():
    with pytest.raises(MI.RegistrationError):
        MI.forecast([out("A", 0.6), out("B", 0.6)], decision_t=T, emitted_at=T,
                    outcome="reversal_contract_price", horizon_s=300, registration=reg(fitted_end=80.0),
                    scored_start_t=60.0)


def test_registration_missing_fields_is_refused():
    bad = reg()
    del bad["weights"]
    with pytest.raises(MI.RegistrationError):
        MI.check_registration(bad, scored_start_t=60.0)


def test_matched_inputs_produce_a_master_forecast():
    r = MI.forecast([out("A", 0.6), out("B", 0.62)], decision_t=T, emitted_at=T,
                    outcome="reversal_contract_price", horizon_s=300, registration=reg(), scored_start_t=60.0)
    assert r.engine_id == "MASTER" and r.abstain is False
    assert 0.0 <= r.probability <= 1.0


def test_engine_targeting_another_horizon_is_refused():
    with pytest.raises(I.InterfaceError):
        MI.forecast([out("A", 0.6), out("B", 0.6, horizon=60)], decision_t=T, emitted_at=T,
                    outcome="reversal_contract_price", horizon_s=300, registration=reg(), scored_start_t=60.0)


def test_engine_bound_to_different_outcome_is_refused():
    with pytest.raises(I.InterfaceError):
        MI.forecast([out("A", 0.6), out("B", 0.6)], decision_t=T, emitted_at=T,
                    outcome="reversal_settlement", horizon_s=300, registration=reg(), scored_start_t=60.0)


def test_stale_input_is_not_used_and_one_fresh_input_abstains():
    stale = out("B", 0.6, outcome_receipt=T - 10.0)   # older than MAX_AGE_S in the combiner
    r = MI.forecast([out("A", 0.6), stale], decision_t=T, emitted_at=T,
                    outcome="reversal_contract_price", horizon_s=300, registration=reg(), scored_start_t=60.0)
    assert r.abstain is True
