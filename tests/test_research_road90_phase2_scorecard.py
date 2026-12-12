"""Synthetic evidence for the offline scorecard contract."""
import hashlib
import json

import pytest

import research_road90_ledger as ledger
import research_road90_phase2_scorecard as score


PROTOCOL = "a" * 64
EVIDENCE = "e" * 64
ARTIFACT = "c" * 64
BASELINE = "b" * 64


def predict(path, **overrides):
    fields = {"market": "TEST", "side": "UP", "decision_t": 100, "horizon_s": 15, "target": .65,
              "model_id": "challenger", "model_digest": ARTIFACT, "protocol_sha256": PROTOCOL,
              "outcome_id": "bid_higher", "call": "positive", "probability": .8, "emitted_at": 100,
              "entry_ask": .42, "regime": "volatile"}
    fields.update(overrides)
    return ledger.record_prediction(path, fields)


def settle(path, prediction, status="hit", **overrides):
    evidence = {"status": status, "observed_through": prediction["decision_t"] + prediction["horizon_s"],
                "evidence_sha256": EVIDENCE}
    evidence.update(overrides)
    ledger.record_outcome(path, prediction["sha256"], evidence)


def evaluate(path):
    return score.score_records(ledger.read(path), as_of=200)["models"]


def test_unresolved_and_abstained_preserved_in_coverage_and_after_fee_results(tmp_path):
    path = tmp_path / "sample.jsonl"
    hit = predict(path)
    settle(path, hit, execution={"kind": "hypothetical_replay", "qty": 1.5, "fees_cents": 3,
                                 "entry_at": 103, "exit_at": 114, "entry_price": .42, "exit_price": .62})
    miss = predict(path, decision_t=116, emitted_at=116, probability=.7)
    settle(path, miss, "missed", execution={"kind": "hypothetical_replay", "qty": 1., "fees_cents": 4,
                                            "entry_at": 120, "exit_at": 131, "entry_price": .42, "exit_price": .4})
    predict(path, decision_t=132, emitted_at=132, probability=.61)
    p = predict(path, decision_t=150, emitted_at=150, call="abstain", probability=None)
    settle(path, p, "hit")
    p = predict(path, decision_t=166, emitted_at=166, probability=.58)
    settle(path, p, "not_filled", execution={"kind": "hypothetical_replay", "qty": 0, "fees_cents": 0})
    result, = evaluate(path)
    report = result["overall"]
    assert report["opportunities"] == 5
    assert report["coverage"] == .8 and report["scored_calls"] == 2 and report["incorrect"] == 1
    assert report["outcomes"]["unresolved"] == report["outcomes"]["not_filled"] == 1
    assert report["settled"] == 3 and report["resolved_positive_calls"] == 2
    assert report["calibration"]["n"] == 2
    assert report["calibration"]["brier"] == pytest.approx((.2 ** 2 + .7 ** 2) / 2)
    net = report["hypothetical_after_fees"]
    assert net["observed_replays"] == 3 and net["positive_calls_missing_execution"] == 1
    assert (net["average_win_cents"], net["average_loss_cents"], net["expectancy_observed_replay_net_cents"]) == (27, -6, 7)
    assert result["by_price_band"]["above_35c_through_45c"] == report
    assert result["by_regime"]["volatile"] == report


def test_match_baselines_by_full_target_side_horizon_and_entry_quote(tmp_path):
    path = tmp_path / "sample.jsonl"
    for market, entry in (("MATCH", .42), ("MISMATCH", .40)):
        p = predict(path, market=market)
        settle(path, p, "hit")
        base = predict(path, market=market, model_id="quote", model_digest=BASELINE,
                       probability=.4, call="negative", baseline=True, entry_ask=entry)
        settle(path, base, "hit")
    for dim in ({"side": "DOWN"}, {"target": .67}, {"outcome_id": "official_settlement"}, {"horizon_s": 20}):
        p = predict(path, model_id="quote", model_digest=BASELINE, baseline=True, **dim)
        settle(path, p, "hit")
    candidate = next(x for x in evaluate(path) if not x["baseline"])
    pair, = candidate["paired_baselines"]
    assert pair["matched_opportunities"] == 1 and pair["excluded_different_entry_quote"] == 1
    assert pair["direction_pairs"] == 1 and pair["accuracy_delta"] == 1
    assert pair["brier_reduction"] == pytest.approx(.6 ** 2 - .2 ** 2)


def test_matched_label_conflict_cannot_be_used_as_attribution(tmp_path):
    path = tmp_path / "sample.jsonl"
    p = predict(path)
    settle(path, p)
    b = predict(path, model_id="quote", model_digest=BASELINE, baseline=True)
    settle(path, b, "missed")
    with pytest.raises(ValueError, match="different settled labels"):
        evaluate(path)


def test_flip_tracks_unique_events_unresolved_missed_and_late(tmp_path):
    path = tmp_path / "sample.jsonl"
    specs = [
        (100, 100, "positive", "hit", 114, 103, "anticipated"),
        (101, 101, "positive", "hit", 114, 111, "anticipated"),
        (102, 114, "positive", "hit", 114, 114, "anticipated"),
        (103, 103, "negative", "hit", 117, None, "anticipated"),
        (117, 117, "positive", "missed", 114, None, "developing"),
        (130, 130, "positive", "missed", None, None, "anticipated"),
        (160, 160, "positive", None, None, None, "anticipated"),
    ]
    for start, emitted, call, status, onset, delivery, stage in specs:
        p = predict(path, decision_t=start, emitted_at=emitted, call=call, family="flip",
                    outcome_id="contract_bid_reversal", warning_stage=stage)
        if status:
            evidence = {} if onset is None else {"onset_at": onset}
            if delivery is not None:
                evidence["delivered_at"] = delivery
            settle(path, p, status, **evidence)
    warnings = evaluate(path)[0]["reversal_warnings"]
    assert warnings["observed_events"] == 2 and warnings["missed_events"] == 1
    assert warnings["distinct_advance_warnings"] == warnings["repeated_event_warnings"] == 1
    assert warnings["late_warnings"] == warnings["developing_only_warnings"] == 1
    assert warnings["unresolved_warnings"] == warnings["false_alarms"] == 1
    assert warnings["model_lead_s_median"] == 14 and warnings["delivered_lead_s_median"] == 11
    assert warnings["usable_event_counts_by_reaction_s"] == {"3": 1, "5": 1, "10": 1, "15": 0}


@pytest.mark.parametrize("mutate", ("tamper", "outcome_first", "duplicate"))
def test_v2_digests_and_append_order_are_required(tmp_path, mutate):
    path = tmp_path / "sample.jsonl"
    p = predict(path)
    settle(path, p)
    rows = ledger.read(path)
    if mutate == "tamper":
        rows[1]["status"] = "missed"
    elif mutate == "outcome_first":
        rows.reverse()
    else:
        rows.append(rows[0])
    with pytest.raises(ValueError):
        score.score_records(rows, as_of=200)


def test_pinned_export_scope_rejects_protected_and_partially_covered_markets(tmp_path):
    path = tmp_path / "sample.jsonl"
    start = score.NEW_SCOPE_START
    p = predict(path, decision_t=start + 10, emitted_at=start + 10, market_open_t=start, market_close_t=start + 900)
    settle(path, p)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    good = score.read_pinned_ledger(path, digest, as_of=start + 900, window=(start, start + 900),
                                    protocol_sha256=PROTOCOL)
    assert good["models"][0]["overall"]["correct"] == 1
    for scope in ((start - 1, start + 900), (start + 1, start + 900), (start, start + 899)):
        with pytest.raises(ValueError):
            score.read_pinned_ledger(path, digest, as_of=start + 900, window=scope, protocol_sha256=PROTOCOL)
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="digest"):
        score.read_pinned_ledger(path, digest, as_of=start + 900, window=(start, start + 900),
                                 protocol_sha256=PROTOCOL)


def test_rejects_premature_labels_and_unproven_execution(tmp_path):
    path = tmp_path / "early.jsonl"
    settle(path, predict(path), observed_through=110)
    with pytest.raises(ValueError, match="predates"):
        evaluate(path)
    path = tmp_path / "units.jsonl"
    settle(path, predict(path), execution={"kind": "model_forecast"})
    with pytest.raises(ValueError, match="explicit hypothetical replay"):
        evaluate(path)


def test_scanner_metadata_does_not_turn_predictions_into_evidence(tmp_path):
    path = tmp_path / "sample.jsonl"
    fields = score.scanner_prediction_fields({
        "market_ticker": "TEST", "side": "UP", "decision_t": 100, "emitted_at": 100, "close_t": 900,
        "horizon_s": 15, "target": .65, "outcome_id": "bid_rise", "model_id": "model",
        "model_digest": ARTIFACT, "protocol_sha256": PROTOCOL, "call": "positive", "probability": .8,
        "quote": {"ask": .42}, "future_bid": .7, "expected_net": 20,
    })
    assert not {"future_bid", "expected_net"} & fields.keys()
    ledger.record_prediction(path, fields)
    overview = evaluate(path)[0]["overall"]
    assert overview["outcomes"]["unresolved"] == 1 and overview["hypothetical_after_fees"]["sum_net_cents"] is None
