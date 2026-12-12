"""MASTER independence tests. Synthetic values only; no predictive claim."""
import pytest
import research_road90_master as M


def test_each_outcome_and_horizon_is_its_own_record():
    recs = M.forecast_all({("reversal_contract_price", 10): 0.3, ("reversal_settlement", 10): 0.6,
                           ("reversal_contract_price", 15): 0.4, ("reversal_settlement", 15): None}, "d" * 64)
    assert len(recs) == 4
    assert {(r["outcome"], r["horizon_s"]) for r in recs} == {(o, h) for o in M.OUTCOMES for h in M.HORIZONS}


def test_abstention_stays_abstention_not_zero():
    r = M.forecast_record("reversal_settlement", 15, None, "d" * 64)
    assert r["abstain"] is True and r["probability"] is None


def test_probability_without_digest_is_refused():
    with pytest.raises(M.MasterRefused):
        M.forecast_record("reversal_settlement", 15, 0.4, None)


@pytest.mark.parametrize("p", [-0.1, 1.2, float("nan")])
def test_out_of_range_probability_is_refused(p):
    with pytest.raises(M.MasterRefused):
        M.forecast_record("reversal_settlement", 15, p, "d" * 64)


def test_unknown_horizon_or_outcome_is_refused():
    with pytest.raises(M.MasterRefused):
        M.forecast_record("reversal_settlement", 30, 0.4, "d" * 64)
    with pytest.raises(M.MasterRefused):
        M.forecast_record("made_up", 10, 0.4, "d" * 64)


def test_averaging_across_outcomes_or_horizons_is_refused():
    with pytest.raises(M.MasterRefused):
        M.combine([0.3, 0.6])
