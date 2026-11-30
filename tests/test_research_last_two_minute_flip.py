"""Synthetic tests for distinct final-settlement and strike-crossing research."""

import copy
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_last_two_minute_flip as study

START = datetime(2026, 12, 9, tzinfo=timezone.utc)
FIT = 120


def _jsonl(rows):
    return "".join(json.dumps(row) + "\n" for row in rows)


def _records():
    captures, settlements = [], []
    for i in range(FIT + 8):
        opened = START + timedelta(minutes=15 * i)
        close = opened + timedelta(minutes=15)
        row = {"ticker": f"KX-{i}", "opens_at": opened.isoformat(), "closes_at": close.isoformat(),
               "strike_type": "greater_or_equal", "settlement_source": study.BRTI,
               "averaging_window_seconds": 60, "threshold": 60100, "rule_fingerprint": "a" * 64}
        settlements.append(dict(row, observed_at=(close + timedelta(seconds=1)).isoformat(),
                                outcome="UP" if i % 5 == 0 else "DOWN",
                                brti_reference_path=[
                                    {"event_at": (close - timedelta(seconds=j)).isoformat(),
                                     "received_at": (close - timedelta(seconds=j)).isoformat(),
                                     "price": 60200 if i % 2 == 0 and j == 1 else 60000}
                                    for j in range(119, -1, -1)]))
        for seconds in study.CHECKPOINTS:
            at = close - timedelta(seconds=seconds)
            capture = {**row, "seconds_remaining": seconds, "decision_at": at.isoformat(),
                       "reference_source": study.BRTI, "reference_price": 60000,
                       "sigma_per_sqrt_second": .0001,
                       "quote": {"side": "UP", "bid": .08, "ask": .10, "ask_size": 3, "taker_fee_usd": .01,
                                 "event_at": at.isoformat(), "received_at": at.isoformat(), "recorded_at": at.isoformat()}}
            for clock in ("reference_event_at", "reference_received_at", "threshold_received_at",
                          "volatility_received_at", "volatility_window_ended_at", "recorded_live_at",
                          "recorded_at"):
                capture[clock] = at.isoformat()
            capture["volatility_window_started_at"] = (at - timedelta(seconds=60)).isoformat()
            capture["recorded_live_p_up"] = .15
            captures.append(capture)
    target = START + timedelta(minutes=15 * FIT)
    spec = {"schema": study.SCHEMA, "registered_at": START.isoformat(), "develop_from": START.isoformat(),
            "test_from": target.isoformat(), "test_until": (target + timedelta(hours=2)).isoformat(),
            "reference_source": study.BRTI, "slippage_usd": .01,
            "protected": {name: [{"ticker": name, "opens_at": (START - timedelta(days=1)).isoformat()}]
                          for name in study.REQUIRED_COHORTS}}
    return captures, settlements, spec


def test_reports_separate_checkpoints_labels_and_matched_benchmarks():
    captures, settlements, spec = _records()
    result = study.evaluate(_jsonl(captures), _jsonl(settlements), json.dumps(spec))
    assert result["reference_status"] == "OFFICIAL_REFERENCE"
    assert result["assessment_grid_slots"] == 8
    assert result["assessment_slots_without_official_settlement"] == 0
    assert list(result["checkpoints"]) == [str(s) for s in study.CHECKPOINTS]
    for checkpoint in result["checkpoints"].values():
        assert checkpoint["fit"] == FIT - 1  # final development label arrives after the freeze
        assert checkpoint["assessment_opportunities"] == checkpoint["matched_assessment"] == 8
        assert checkpoint["distance_model"]["observed_flips"] == 2
        assert checkpoint["separate_strike_crossing"]["observed_crossings"] == 4
        assert checkpoint["kalshi_mid_exchange_event"]["matched"] == 8
        assert checkpoint["cheap_quote_research_exchange_event"]["cost_measurable"] == 8
        assert checkpoint["matched_by_volatility"]["MEDIUM"]["distance_model"]["n"] == 8
        assert checkpoint["recorded_live_on_identical_markets"]["baseline"]["n"] == 8
    json.dumps(result, allow_nan=False)


def test_late_inputs_missing_crossing_path_and_fake_quotes_remain_unavailable():
    captures, settlements, spec = _records()
    late = captures[-1]
    late["reference_received_at"] = (datetime.fromisoformat(late["decision_at"]) + timedelta(seconds=.1)).isoformat()
    no_clock = captures[-6]
    no_clock["quote"].pop("event_at")
    settlements[-2]["brti_reference_path"].pop()
    result = study.evaluate(_jsonl(captures), _jsonl(settlements), json.dumps(spec))
    at_15 = result["checkpoints"]["15"]
    assert at_15["assessment_missing_evidence"] == 1
    assert at_15["assessment_crossing_labels"] == 6
    assert at_15["kalshi_mid_exchange_event"]["matched"] == 6
    assert at_15["kalshi_mid_receipt_only"]["matched"] == 1


def test_post_checkpoint_volatility_or_late_persistence_remains_unavailable():
    captures, settlements, spec = _records()
    for raw, field in ((captures[-1], "volatility_window_ended_at"), (captures[-6], "recorded_at")):
        at = datetime.fromisoformat(raw["decision_at"])
        raw[field] = (at + timedelta(seconds=2)).isoformat()
    raw = captures[-11]
    raw["recorded_at"] = (datetime.fromisoformat(raw["decision_at"]) + timedelta(milliseconds=200)).isoformat()
    result = study.evaluate(_jsonl(captures), _jsonl(settlements), json.dumps(spec))
    assert result["checkpoints"]["15"]["assessment_missing_evidence"] == 2


def test_duplicate_checkpoint_and_protected_opportunity_fail_closed():
    captures, settlements, spec = _records()
    with pytest.raises(ValueError, match="duplicate snapshot"):
        study.evaluate(_jsonl(captures + [captures[0]]), _jsonl(settlements), json.dumps(spec))
    spec["protected"]["LOCK2"] = [{"ticker": "alias", "opens_at": START.isoformat()}]
    with pytest.raises(ValueError, match="overlaps a protected"):
        study.evaluate(_jsonl(captures), _jsonl(settlements), json.dumps(spec))


def test_display_contract_abstains_and_checks_equality_or_proxy():
    captures, rules, _ = _records()
    raw = copy.deepcopy(captures[0])
    now = datetime.fromisoformat(raw["decision_at"])
    result = study.display_payload(raw, rules[0], now)
    assert result["seconds_remaining"] == 120
    assert result["trailing_side"] == "UP" and result["trailing_ask"] == .10
    assert result["p_trailing_wins"] is None and result["p_strike_crossing"] is None
    raw["reference_price"] = raw["threshold"]
    assert study.display_payload(raw, rules[0], now)["leading_side"] == "UP"
    raw["reference_source"] = "Coinbase spot proxy"
    assert study.display_payload(raw, rules[0], now)["status"] == "INSUFFICIENT_DATA"
    assert study.display_payload(captures[0], rules[0], now + timedelta(seconds=6))["leading_side"] is None
    raw = copy.deepcopy(captures[0])
    raw["quote"]["event_at"] = (now - timedelta(seconds=4)).isoformat()
    display = study.display_payload(raw, rules[0], now + timedelta(seconds=2))
    assert display["trailing_side"] == "UP" and display["trailing_ask"] is None


def test_flow_ablation_requires_both_venues_and_scores_identical_markets():
    captures, rules, spec = _records()
    for raw in captures:
        if raw["seconds_remaining"] != 120:
            continue
        at = datetime.fromisoformat(raw["decision_at"])
        raw["trade_captures"], raw["books"] = {}, {}
        for venue, product in study.VENUES.items():
            raw["trade_captures"][venue] = {
                "product": product, "continuous_coverage": True,
                "coverage_started_at": (at - timedelta(seconds=60)).isoformat(),
                "coverage_through_at": at.isoformat(), "coverage_verified_at": at.isoformat(),
                "trades": [{"trade_id": "1", "price": "60000", "btc": "1", "aggressor": "buy",
                            "event_at": at.isoformat(), "received_at": at.isoformat()}],
            }
            raw["books"][venue] = {"product": product, "quality": "VERIFIED", "depth_levels": 20,
                                   "bid_btc": 20, "ask_btc": 10, "event_at": at.isoformat(),
                                   "received_at": at.isoformat()}
    captures[-5]["trade_captures"]["kraken"]["coverage_verified_at"] = None
    result = study.evaluate(_jsonl(captures), _jsonl(rules), json.dumps(spec))["checkpoints"]["120"]
    assert result["matched_assessment"] == 8
    assert result["assessment_flow_and_depth"] == 7
    ablation = result["flow_and_depth_ablation"]
    assert ablation["model"]["n"] == ablation["distance_control"]["n"] == 7


def test_partial_official_average_uses_only_original_causal_prefix():
    captures, rules, spec = _records()
    for raw in captures[-10:]:
        if raw["seconds_remaining"] != 15:
            continue
        close = datetime.fromisoformat(raw["closes_at"])
        raw["brti_partial_samples"] = [
            {"price": 60150 if i > 15 else 60000, "event_at": (close - timedelta(seconds=i)).isoformat(),
             "received_at": (close - timedelta(seconds=i)).isoformat()}
            for i in range(59, 14, -1)]
    captures[-1]["brti_partial_samples"][-1]["received_at"] = captures[-1]["closes_at"]
    result = study.evaluate(_jsonl(captures), _jsonl(rules), json.dumps(spec))["checkpoints"]["15"]
    comparison = result["partial_settlement_average_baseline"]
    assert comparison["official_prefix_model"]["n"] == comparison["volatility_distance_baseline"]["n"] == 1
    assert comparison["official_prefix_model"]["calibration"][0]["mean_probability"] > .95
