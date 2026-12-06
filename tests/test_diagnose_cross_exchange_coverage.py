import csv
import gzip
import hashlib
import json
import sqlite3
from datetime import datetime, timezone

import pytest

from scripts.diagnose_cross_exchange_coverage import diagnose, evaluate_window


DECISION = datetime(2026, 12, 1, 1, tzinfo=timezone.utc).timestamp()
BOOK_FIELDS = ("ts", "venue", "status", "mid", "buy_1s", "sell_1s", "trade_cov_s")


def _write_bundle(path, omit_coinbase_second=None):
    rows = []
    for venue in ("coinbase", "kraken"):
        for offset in range(-29, 1):
            stamp = DECISION + offset
            buy = 0.2 if offset == -15 else 0.0
            if venue == "coinbase" and offset == omit_coinbase_second:
                continue
            rows.append((stamp, venue, "LIVE", 60000.0, buy, 0.0, 1.0))
    books = path / "books.csv.gz"
    with gzip.open(books, "wt", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(BOOK_FIELDS)
        writer.writerows(rows)
    manifest = {
        "since": "2026-12-01T00:00:00+00:00",
        "until_exclusive": "2026-12-02T03:30:00+00:00",
        "files": {
            books.name: {
                "bytes": books.stat().st_size,
                "sha256": hashlib.sha256(books.read_bytes()).hexdigest(),
            }
        },
    }
    manifest_path = path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest))
    digest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    decisions = path / "decisions.csv"
    with decisions.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("decision_id", "decision_ts"))
        writer.writerow(("sample-1", DECISION))
    return books, digest, decisions


def _write_source(path):
    with sqlite3.connect(path) as db:
        db.execute(
            """CREATE TABLE book_seconds(
               ts REAL,venue TEXT,status TEXT,mid REAL,buy_1s REAL,sell_1s REAL,trade_cov_s REAL)"""
        )
        db.execute("CREATE TABLE trade_coverage(venue TEXT,event TEXT,at REAL)")
        db.execute(
            """CREATE TABLE trades(
               venue TEXT,received_ts REAL,event_ts REAL,side TEXT,size REAL,price REAL)"""
        )
        for venue in ("coinbase", "kraken"):
            db.execute("INSERT INTO trade_coverage VALUES(?,?,?)", (venue, "START", DECISION - 100))
            for offset in range(-29, 1):
                db.execute(
                    "INSERT INTO book_seconds VALUES(?,?,?,?,?,?,?)",
                    (
                        DECISION + offset,
                        venue,
                        "LIVE",
                        60000.0,
                        0.2 if offset == -15 else 0.0,
                        0.0,
                        1.0,
                    ),
                )
            db.execute(
                "INSERT INTO trades VALUES(?,?,?,?,?,?)",
                (venue, DECISION - 15, DECISION - 15, "buy", 0.2, 60000.0),
            )


def test_window_evaluation_distinguishes_zero_volume_from_missing_coverage():
    rows = [
        {
            "ts": stamp,
            "status": "LIVE",
            "mid": 60000,
            "buy_1s": 0,
            "sell_1s": 0,
            "trade_cov_s": 1,
        }
        for stamp in range(101, 121)
    ]
    assert evaluate_window(rows, 100, 120)["status"] == "ZERO_EXECUTED_VOLUME"
    for row in rows:
        row["trade_cov_s"] = 0
    assert evaluate_window(rows, 100, 120)["status"] == "NO_ACCEPTED_RECEIPTS"
    duplicate = [
        {
            "ts": 101,
            "status": "LIVE",
            "mid": 1,
            "buy_1s": 1,
            "sell_1s": 0,
            "trade_cov_s": 1,
        }
    ] * 2
    assert evaluate_window(duplicate, 100, 102)["status"] == "DUPLICATE_RECEIPT_TIMESTAMP"


def test_source_export_diagnostic_localizes_export_gap_and_checks_rollups(tmp_path):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    _, manifest_sha, decisions = _write_bundle(bundle, omit_coinbase_second=-20)
    source = tmp_path / "source.sqlite"
    _write_source(source)
    before = hashlib.sha256(source.read_bytes()).digest()

    report = diagnose(source, bundle, manifest_sha, decisions)

    assert hashlib.sha256(source.read_bytes()).digest() == before
    assert report["status"] == "READ_ONLY_DEVELOPMENT_SOURCE_EXPORT_RECONCILIATION"
    assert report["decisions_checked"] == 1
    coinbase = next(row for row in report["decisions"] if row["venue"] == "coinbase")
    assert coinbase["source_rows"] == 30
    assert coinbase["export_rows"] == 29
    assert coinbase["source_statuses"] == {"LIVE": 30}
    assert coinbase["source_trade_coverage_values"] == {"1.0": 30}
    assert coinbase["source_trade_coverage_column_available"]
    assert coinbase["source_only_rows"] == 1
    assert coinbase["raw_trade_audit"]["trade_rows_by_side"] == {"buy": 1}
    assert coinbase["raw_trade_audit"]["rollup_rows_checked"] == 30
    assert coinbase["raw_trade_audit"]["rollup_mismatches"] == 0
    windows = {row["window"]: row for row in coinbase["windows"]}
    assert windows["prior_20s"]["source"]["status"] == "OBSERVED"
    assert windows["prior_20s"]["export"]["status"] == "INTERNAL_GAP"
    assert windows["prior_20s"]["cause"] == "EXPORT_OR_ALIGNMENT_LOSS"
    assert windows["recent_10s"]["cause"] == "LEGITIMATE_ZERO_EXECUTED_VOLUME"
    assert windows["recent_10s"]["capture"]["uninterrupted_declared_capture"]


def test_diagnostic_rejects_protected_decision_timestamps(tmp_path):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    _, manifest_sha, decisions = _write_bundle(bundle)
    with decisions.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("decision_id", "decision_ts"))
        writer.writerow(("protected", DECISION + 28 * 3_600))
    source = tmp_path / "source.sqlite"
    _write_source(source)

    with pytest.raises(ValueError, match="outside the verified development export"):
        diagnose(source, bundle, manifest_sha, decisions)
