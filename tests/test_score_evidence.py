"""Independent synthetic reconciliation of locks, quotes and outcome targets."""

import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from audit_five_accuracy import audit
from opening_research_evidence import classify_opening
from research_opening_sequence import _benchmark
from shadow_lock_report import classify, report, score_class

OPEN = datetime(2026, 11, 29, 7, 15, tzinfo=timezone.utc)
CLOSE = OPEN + timedelta(minutes=15)


def stamp(seconds):
    return (OPEN + timedelta(seconds=seconds)).isoformat()


def test_timings_require_actual_inference_and_publication_clock():
    whole = {"latest_feature_received_at": stamp(-2), "inferred_at": stamp(-1), "recorded_at": stamp(0)}
    assert classify_opening(whole, OPEN, CLOSE) == "OPENING_PROSPECTIVE"
    assert classify_opening(dict(whole, inferred_at=stamp(1), recorded_at=stamp(1)), OPEN, CLOSE) == "DELAYED_OPENING_SNAPSHOT"
    assert classify_opening(dict(whole, latest_feature_received_at=stamp(1), inferred_at=stamp(2),
                                 recorded_at=stamp(2)), OPEN, CLOSE) == "BEFORE_SETTLEMENT"
    assert classify_opening(dict(whole, recorded_at=stamp(900)), OPEN, CLOSE) == "RETROSPECTIVE"
    assert classify_opening({"recorded_at": stamp(61)}, OPEN, CLOSE) == "UNVERIFIED"
    assert classify_opening(None, OPEN, CLOSE) == "MISSING"
    candidate = {"p_up": .7, "call": "UP", "model_version": "fixture", "latest_input_at": stamp(-2),
                 "locked_at": stamp(0)}
    assert _benchmark("IND1", candidate, OPEN) is None
    assert _benchmark("IND1", dict(candidate, inferred_at=stamp(-1)), OPEN) == (.7, "UP", "fixture")
    assert _benchmark("IND1", dict(candidate, inferred_at=stamp(1)), OPEN) is None
    report_lock = {"opens_at": stamp(0), "closes_at": stamp(900), "recorded_at": stamp(-1),
                   "timing": {"ai1_input_cutoff": stamp(-2)}}
    assert classify(report_lock) == "INVALID_TIMING"
    report_lock["recorded_at"] = stamp(20)
    assert classify(report_lock) == "OPENING_LIVE"  # original LOCK2 tolerance
    report_lock["timing"]["ai1_max_input_received_at"] = stamp(1)
    assert classify(report_lock) == "INVALID_TIMING"


def _ledger(db):
    db.executescript("""
        CREATE TABLE outcomes7(ticker TEXT,opens_at TEXT,outcome TEXT,seen_at TEXT);
        CREATE TABLE official_outcome_conflicts(ticker TEXT);
        CREATE TABLE openings(ticker TEXT,opens_at TEXT,closes_at TEXT,generated_at TEXT,kind TEXT,
          combined TEXT,live TEXT,challenger TEXT);
        CREATE TABLE minute6(ticker TEXT,opens_at TEXT,closes_at TEXT,locked_at TEXT,cutoff TEXT,direction TEXT,payload TEXT);
        CREATE TABLE first6(ticker TEXT,opens_at TEXT,locked_at TEXT,reference_open REAL,direction TEXT);
        CREATE TABLE first6_outcomes(ticker TEXT,opens_at TEXT,reference_open REAL,reference_6m REAL,outcome TEXT,recorded_at TEXT);
    """)
    db.execute("INSERT INTO outcomes7 VALUES ('X',?,'UP',?)", (stamp(0), stamp(901)))
    db.execute("INSERT INTO openings VALUES ('X',?,?,?,'READY','UP','WAIT','DOWN')", (stamp(0), stamp(900), stamp(2)))


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), -.1, 1.1, True, "0.7", {}])
def test_shadow_report_rejects_invalid_p_and_uses_matched_fresh_receipts(tmp_path, invalid):
    ledger, quotes, locks = (tmp_path / name for name in ("ledger", "quotes", "locks"))
    with sqlite3.connect(ledger) as db:
        _ledger(db)
        db.execute("INSERT INTO outcomes7 VALUES ('Y',?,'DOWN',?)", (stamp(900), stamp(1801)))
    with sqlite3.connect(quotes) as db:
        db.execute("CREATE TABLE btc_engine_opening(mode,ticker,payload)")
        db.execute("CREATE TABLE opening_quote_snapshots(mode,ticker,observed_at,opens_at,quote_event_time,up_bid,up_ask,payload)")
        for observed, event, recorded, bid, ask in ((-5, -6, -4, .1, .2), (-1, -2, 0, .6, .7),
                                                     (1, 0, 4, .1, .2), (2, 1, 2, .8, .3), (3, 2, 3, .8, .9)):
            db.execute("INSERT INTO opening_quote_snapshots VALUES ('PUBLIC MARKET DATA','X',?,?,?,?,?,?)",
                       (stamp(observed), stamp(0), stamp(event), bid, ask,
                        json.dumps({"received_at": stamp(observed), "recorded_at": stamp(recorded)})))
    locks.write_text(json.dumps({"ticker": "X", "opens_at": stamp(0), "closes_at": stamp(900),
                                 "recorded_at": stamp(61), "ai1_recorded_p_up": .45,
                                 "timing": {"inference_started_at": stamp(60),
                                            "ai1_input_cutoff": stamp(0), "ai1_max_input_received_at": stamp(0),
                                            "ai1_generated_at": stamp(2)},
                                 "candidates": {"IND1": {"p_up": invalid}, "GBX1": {"p_up": .7}}}) + "\n")
    value = report(ledger, quotes, locks, (OPEN, OPEN + timedelta(minutes=30)))
    assert value["registered_settled_opportunities"] == 2 and value["missing_settled_locks"] == 1
    candidates = value["DELAYED_FROZEN"]["candidates"]
    assert candidates["IND1"]["n"] == 0 and candidates["IND1"]["invalid"] == 1
    assert candidates["CAL1"]["missing"] == 1
    assert candidates["GBX1"]["ai1_same_markets"]["wrong"] == 1
    assert candidates["GBX1"]["kalshi_benchmark"]["kalshi"]["brier"] == pytest.approx((.65 - 1) ** 2)
    assert value["strict_timing_counts"]["DELAYED_OPENING_SNAPSHOT"] == 1
    assert value["proven_at_open"]["settled"] == 0
    json.dumps(value, allow_nan=False)


def test_malformed_probability_container_and_overflowing_integer_fail_closed():
    rows = [{"ticker": "X", "ai1_recorded_p_up": .7, "candidates": {"IND1": 7, "GBX1": {"p_up": 10**400}}}]
    result = score_class(rows, {"X": "UP"}, {})
    assert result["candidates"]["IND1"] == {"n": 0, "invalid": 1, "missing": 0}
    assert result["candidates"]["GBX1"] == {"n": 0, "invalid": 1, "missing": 0}


def test_independent_five_call_audit_keeps_targets_and_cutoffs_separate():
    db = sqlite3.connect(":memory:")
    _ledger(db)
    db.execute("INSERT INTO outcomes7 VALUES ('C',?,'UP',?)", (stamp(0), stamp(901)))
    db.execute("INSERT INTO official_outcome_conflicts VALUES ('C')")
    db.execute("INSERT INTO minute6 VALUES ('X',?,?,?,?, 'UP',?)", (stamp(0), stamp(900), stamp(370), stamp(360),
                                                                  json.dumps({"eligible": 2})))
    db.execute("INSERT INTO first6 VALUES ('X',?,?,100,'UP')", (stamp(0), stamp(10)))
    db.execute("INSERT INTO first6_outcomes VALUES ('X',?,100,99,'DOWN',?)", (stamp(0), stamp(367)))
    scored = audit(db, OPEN, CLOSE)
    assert scored["models"]["COMBINED CALL"]["correct"] == 1
    assert scored["models"]["AI #1"]["wait"] == 1
    assert scored["models"]["AI #2"]["wrong"] == 1
    assert scored["models"]["FIRST 6 MIN"]["wrong"] == 1
    assert scored["models"]["MINUTE-6 FINAL"]["correct"] == 1
    assert all(cell["eligible"] == 1 for cell in scored["models"].values())
    db.close()


def test_input_receipts_after_the_reference_cutoff_but_before_the_open_stay_opening_live():
    # Live case (18:00 lock): reference cutoff 17:59:59.921, another source received 17:59:59.968, both pre-open.
    lock = {"opens_at": stamp(0), "closes_at": stamp(900), "recorded_at": stamp(10.7),
            "timing": {"ai1_input_cutoff": stamp(-0.079), "ai1_max_input_received_at": stamp(-0.032),
                       "inference_started_at": stamp(10.7), "ai1_generated_at": stamp(2.6), "flow_cutoff": stamp(0),
                       "flow_last_row_at": {"coinbase": stamp(-1), "kraken": stamp(-1)}}}
    assert classify(lock) == "OPENING_LIVE"


def test_kalshi_receipt_timed_tier_when_the_exchange_clock_is_never_recorded(tmp_path):
    ledger, quotes, locks = (tmp_path / name for name in ("ledger", "quotes", "locks"))
    with sqlite3.connect(ledger) as db:
        _ledger(db)
    with sqlite3.connect(quotes) as db:
        db.execute("CREATE TABLE btc_engine_opening(mode,ticker,payload)")
        db.execute("CREATE TABLE opening_quote_snapshots(mode,ticker,observed_at,opens_at,quote_event_time,up_bid,up_ask,payload)")
        for observed, recorded, bid, ask in ((1, 1.1, .52, .53), (3, 3.1, .9, .95)):          # 3 s: after the call
            db.execute("INSERT INTO opening_quote_snapshots VALUES ('PUBLIC MARKET DATA','X',?,?,NULL,?,?,?)",
                       (stamp(observed), stamp(0), bid, ask,
                        json.dumps({"received_at": stamp(observed), "recorded_at": stamp(recorded)})))
    locks.write_text(json.dumps({"ticker": "X", "opens_at": stamp(0), "closes_at": stamp(900), "recorded_at": stamp(5),
                                 "ai1_recorded_p_up": .5, "timing": {"inference_started_at": stamp(5),
                                 "ai1_input_cutoff": stamp(-.1), "ai1_max_input_received_at": stamp(-.1),
                                 "ai1_generated_at": stamp(2)}, "candidates": {"GBX1": {"p_up": .6}}}) + "\n")
    value = report(ledger, quotes, locks, (OPEN, OPEN + timedelta(minutes=15)))
    live = value["OPENING_LIVE"]
    assert live["kalshi"]["coverage"] == 0                                     # strict tier: no exchange clock
    rt = live["kalshi_receipt_timed"]
    assert rt["kalshi"]["coverage"] == 1 and rt["kalshi"]["freshness_s_max"] == 1.0
    assert rt["candidates"]["GBX1"]["kalshi"]["brier"] == pytest.approx((.525 - 1) ** 2)
