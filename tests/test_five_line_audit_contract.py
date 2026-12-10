"""Read-only five-line audit and dashboard reconciliation fixtures."""

import hashlib
import json
import sqlite3
from datetime import timedelta

import pytest

from tests.test_score_evidence import CLOSE, OPEN, _ledger, stamp
from audit_five_accuracy import MODELS, audit, dashboard_differences, official_export


def test_official_export_requires_matching_digest_and_valid_unique_clock(tmp_path):
    path = tmp_path / "official.jsonl"
    row = {"ticker": "X", "opens_at": stamp(0), "closes_at": stamp(900),
           "outcome": "UP", "observed_at": stamp(901)}
    path.write_text(json.dumps(row) + "\n")
    assert official_export(path, hashlib.sha256(path.read_bytes()).hexdigest()) == {"X": (OPEN, "UP")}
    with pytest.raises(ValueError, match="SHA-256"):
        official_export(path, "bad")
    path.write_bytes(path.read_bytes() * 2)
    with pytest.raises(ValueError, match="duplicate"):
        official_export(path, hashlib.sha256(path.read_bytes()).hexdigest())


def test_model_metrics_use_actual_calls_and_report_missing_independent_labels():
    db = sqlite3.connect(":memory:")
    _ledger(db)
    for name, kind in (("claimed_at", "TEXT"), ("combined_up", "REAL"), ("live_up", "REAL"), ("challenger_up", "REAL")):
        db.execute(f"ALTER TABLE openings ADD COLUMN {name} {kind}")
    db.execute("UPDATE openings SET claimed_at=?,combined_up=.7,live_up=.51,challenger_up=2.0 WHERE ticker='X'", (stamp(4),))
    db.execute("CREATE TABLE opening_models(ticker,model,recorded_at)")
    db.execute("INSERT INTO opening_models VALUES ('X','model-x',?)", (stamp(4),))
    db.execute("INSERT INTO outcomes7 VALUES ('Y',?,'DOWN',?)", (stamp(900), stamp(1801)))
    db.execute("INSERT INTO outcomes7 VALUES ('Z',?,'UP',?)", (stamp(1800), stamp(2701)))
    end = OPEN + timedelta(minutes=45)
    result = audit(db, OPEN, end, official={"X": (OPEN, "UP"), "Y": (CLOSE, "UP")}, now=end)
    assert list(result["models"]) == list(MODELS)
    assert result["last_updated"] == end.isoformat()
    assert result["settlement_reconciliation"] == {
        "matched": 1, "missing_in_official_export": 1, "conflicting_official_outcome": 1,
        "official_without_eligible_ledger_result": 0,
    }
    assert result["models"]["COMBINED CALL"]["probability_metrics"]["brier"] == pytest.approx(.09)
    assert result["models"]["AI #1"]["recorded_model_versions"] == {"model-x": 1}
    assert result["models"]["AI #1"]["wait"] == 1
    assert result["models"]["AI #2"]["wrong"] == 1
    assert result["models"]["AI #2"]["probability_metrics"]["invalid"] == 1
    assert result["models"]["AI #2"]["probability_metrics"]["brier"] is None
    assert result["recorded_timing"] == {"after_open": 1}
    official_miss = audit(db, OPEN, end, official={"X": (OPEN, "DOWN")})
    assert official_miss["settlement_evidence"] == "NO_MATCHED_SETTLEMENTS"
    assert official_miss["models"]["COMBINED CALL"]["accuracy"] is None
    json.dumps(result, allow_nan=False)
    db.close()


def test_dashboard_differences_require_the_same_window_and_actual_counts():
    db = sqlite3.connect(":memory:")
    _ledger(db)
    result = audit(db, OPEN, CLOSE, as_of=OPEN + timedelta(seconds=1000))
    dashboard = {"generated_at": stamp(1000), "scoreboard7": {"window": {"start": stamp(0), "end": stamp(900)},
                                 "models": {name: dict(val) for name, val in result["models"].items()}}}
    assert dashboard_differences(result, dashboard)["status"] == "MATCH"
    dashboard["scoreboard7"]["models"]["AI #1"]["wait"] = 0
    assert dashboard_differences(result, dashboard)["models"]["AI #1"]["wait"] == {"dashboard": 0, "audit": 1}
    old = audit(db, OPEN, CLOSE, as_of=CLOSE)
    assert old["models"]["AI #1"]["eligible"] == 0
    assert dashboard_differences(old, dashboard)["status"] == "AS_OF_MISMATCH"
    dashboard["scoreboard7"]["window"]["end"] = stamp(1800)
    assert dashboard_differences(result, dashboard) == {"status": "WINDOW_MISMATCH"}
    assert dashboard_differences(result, {"scoreboard7": None}) == {"status": "DASHBOARD_UNAVAILABLE"}
    db.close()
