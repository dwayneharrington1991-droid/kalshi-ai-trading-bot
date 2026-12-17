import numpy as np
import pytest

from research_road94_price_path import BOUNDS
from research_road94_rare_opportunities import collect, expand_risks, high_upside, incidence, observed_first
from scalp_alert_preview import contract_percent


def test_percentage_preserves_fractional_quote_and_missing_price():
    assert [contract_percent(price) for price in (.14, .001, .0001, .425, None, float("nan"))] == [
        "14%", "0.1%", "0.01%", "42.5%", "—", "—",
    ]


def test_competing_risks_preserve_probability_mass():
    hazard = np.array([[[.5, .2, .2, .1], [.4, .3, .2, .1]]])
    totals = incidence(hazard, [0, 1, 2, 3])
    assert totals["target"][0] == pytest.approx(.35)
    assert sum(x[0] for x in totals.values()) == pytest.approx(1.)
    _, y = expand_risks(np.array([[1.], [2.]]), [("target", 12), ("unobserved", 11)], 4)
    assert y.tolist() == [0, 0, 1, 0, 0, 3]


def test_no_delayed_target_after_gap_repricing_or_intervening_stop():
    path = np.tile([.29, .30], (50, 1))
    path[10:18, 0] = .65
    assert observed_first(path, .65, 5) == ("target", 15)
    path[13, 0] = .20
    assert observed_first(path, .65, 5) == ("downside", 13)
    path[13, 0] = np.nan
    assert observed_first(path, .65, 5) == ("unobserved", 13)
    path[7, 1] = .31
    assert observed_first(path, .65, 5) == ("entry_repriced", 7)


def test_assessment_cannot_be_admitted_and_small_appreciation_is_ineligible():
    assert high_upside(.30, .55)
    assert not high_upside(.30, .42)
    assert not high_upside(.71, .99)
    with pytest.raises(ValueError, match="assessment"):
        collect({(BOUNDS[2], True): []}, {})


def test_fair_value_shock_separates_up_down_prices_and_their_sensitivities():
    from research_road90_settlement_scenario import Rule, Tick
    from research_road94_collective_receipts import Forecast
    from research_road94_response_sensitivity import sensitivity

    sha = "a" * 64
    rule = Rule("ticker", "official", sha, 100, 100., "greater", 5, 1, 0)
    offset = 98
    reference = Tick("official", offset, offset, 100.)
    inputs = dict(decision=offset, reference=reference, sigma=.1, artifact_sha=sha,
                  forecast=Forecast(0., 5, offset, offset, offset, sha),
                  yes_bid=.40, yes_ask=.42, no_bid=.56, no_ask=.62)
    ticks = [Tick("official", k, k, 100.) for k in range(96, 99)]
    result = sensitivity(rule, average_ticks=iter(ticks), **inputs)["side_stats"]
    slope = result["UP"]["price_sensitivity_per_btc_bp"]
    assert slope > 0 and result["DOWN"]["price_sensitivity_per_btc_bp"] == pytest.approx(-slope)
    assert result["UP"]["model_minus_ask_fraction"] == pytest.approx(.08)
    assert sensitivity(rule, average_ticks=ticks[:-1], **inputs)["side_stats"] == {}
