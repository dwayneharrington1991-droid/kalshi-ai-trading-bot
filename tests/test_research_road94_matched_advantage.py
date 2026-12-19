from dataclasses import replace

import numpy as np
import pytest

from research_road94_matched_advantage import (Observation, assess_row, cost_report, day_interval, summarize)
from research_road94_cross_source_value import context
from tests.test_research_road90_official_settlement import AT, CLOSE, OPEN, packet


def observations():
    return [
        Observation("yes", float(OPEN), 30, True,
                    {"quote_mid": .7, "reference_sign": 1., "independent_average_scenario": .8,
                     "btc_only": .6, "kalshi_only": .72, "btc_kalshi": .78, "master": .8}),
        Observation("no", float(CLOSE), 30, False,
                    {"quote_mid": .3, "reference_sign": 0., "independent_average_scenario": .25,
                     "btc_only": .4, "kalshi_only": .27, "btc_kalshi": .2, "master": .1}),
    ]


def test_probability_improvement_is_distinct_from_directional_disagreement():
    rows = observations()
    report = summarize(rows, ("btc_only", "kalshi_only", "btc_kalshi", "master"), 0.)[30]
    assert report["complete_probability_roster_markets"] == 2
    measured = report["probability_common_sample"]["btc_kalshi"]
    assert measured["disagreements"] == 0
    assert measured["candidate_correct"] == measured["baseline_correct"] == 2
    assert measured["brier_difference"] < 0
    assert measured["brier_difference_interval"] is None


def test_complete_roster_controls_pairs_and_retains_attrition():
    rows = observations()
    rows[0] = replace(rows[0], estimates={k: v for k, v in rows[0].estimates.items() if k != "master"})
    report = summarize(rows, ("btc_only", "kalshi_only", "btc_kalshi", "master"), 0.)[30]
    assert report["complete_probability_roster_markets"] == 1
    assert report["missing_by_model"]["master"] == 1
    assert report["probability_common_sample"]["btc_only"]["markets"] == 1
    assert report["directional_redundancy_pairwise"]["btc_only"]["matched"] == 2


def test_late_forecast_receipt_rejected_before_outcome_scoring():
    values = packet()
    values["model_predictions"] = {
        "btc_only": {"ticker": values["market_metadata"]["ticker"], "sha256": "a" * 64,
                     "outcome": "KXBTC15M_OFFICIAL_YES", "probability": .7,
                     "input_cutoff": AT - 1, "emitted_at": AT, "available_at": AT + 1}}
    with pytest.raises(ValueError, match="decision cutoff"):
        assess_row(values, (OPEN, CLOSE), CLOSE + 60, {"btc_only": "a" * 64}, 1, None)
    values["model_predictions"]["btc_only"]["available_at"] = AT
    assert assess_row(values, (OPEN, CLOSE), CLOSE + 60, {"btc_only": "a" * 64}, 1, None).estimates["btc_only"] == .7


def test_costs_use_manual_delay_and_keep_missing_matched_entries():
    rows = observations()
    rows = [replace(r, fee_multiplier=1., available={d: {"UP": .50} for d in (3, 5, 10, 15)}) for r in rows]
    cost = cost_report(rows, "btc_only", "quote_mid", .01)[5]
    assert cost["matched_priced_attempts"] == 1
    assert cost["candidate_unpriced"] == 1
    assert cost["candidate_net_dollars_per_matched_attempt"] == pytest.approx(.47)


def test_spot_context_waits_for_minute_close_and_delay():
    tape = np.column_stack((np.arange(60, 1080, 60), np.arange(100., 117.)))
    assert context(tape, 424, 1, 5)[0] == pytest.approx(np.log(105 / 104) * 10_000)
    assert context(tape, 425, 1, 5)[0] == pytest.approx(np.log(106 / 105) * 10_000)


def test_paired_interval_requires_market_and_day_support():
    assert day_interval(np.ones(100), np.arange(100), .05) is None
    result = day_interval(np.full(120, -.01), np.repeat(np.arange(15), 8) * 86400, .05)
    assert result["lower"] == pytest.approx(-.01)


def test_registered_actual_lock_offset_distinct_from_nominal_minute_six():
    values = packet()
    values["decision_at"] = OPEN + 365
    values["reference"] = {"index": "CF_BENCHMARKS_BRTI", "event_t": OPEN + 365,
                           "receipt_t": OPEN + 365, "price": 101.}
    values["volatility"] = []
    values["known_average"] = []
    actual = assess_row(values, (OPEN, CLOSE), CLOSE + 60, {}, 1, None, (365,))
    assert actual.stage == 535 and actual.estimates["reference_sign"] == 1.
    with pytest.raises(ValueError, match="stage clock"):
        assess_row(values, (OPEN, CLOSE), CLOSE + 60, {}, 1, None, (360,))
