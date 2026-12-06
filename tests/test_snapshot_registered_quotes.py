import gzip
import hashlib
import json
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import export_sledgehammer_development as ex  # noqa: E402
import snapshot_registered_quotes as snap  # noqa: E402

LO = ex.epoch("2026-12-08T00:00:00Z")
HI = LO + 1800


def journal(path):
    """Same schema and indexes as the live 8768 journal (sqlite_master on Oracle, 2026-12-06)."""
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
            CREATE TABLE predictions (id INTEGER PRIMARY KEY, mode TEXT, ticker TEXT, timestamp TEXT, direction TEXT,
                scalp TEXT, probability_up REAL, probability_down REAL, payload TEXT, settlement_up INTEGER,
                settlement_origin TEXT NOT NULL DEFAULT 'legacy_unknown', settled_at TEXT, outcome_last_attempt TEXT,
                UNIQUE(mode,ticker,timestamp));
            CREATE INDEX predictions_ticker_mode ON predictions(ticker,mode);
            CREATE TABLE btc_engine_contracts (mode TEXT,ticker TEXT,closes_at TEXT,revisions INTEGER NOT NULL DEFAULT 0,
                latest_at TEXT,PRIMARY KEY(mode,ticker));
            CREATE INDEX btc_engine_contracts_close ON btc_engine_contracts(closes_at DESC,mode,ticker);
        """)
        feats = list(ex.sc.FEATURES)
        rid = 0
        for k, tk in enumerate(("KXBTC15M-26DEC080015-15", "KXBTC15M-26DEC080030-30")):
            opened = LO + 900 * k
            db.execute("INSERT INTO btc_engine_contracts(mode,ticker,closes_at) VALUES (?,?,?)",
                       (ex.sc.MODE, tk, ex.iso(opened + 900)))
            for t in range(0, 900, 7):
                rid += 1
                payload = {"market": {"observed_at": ex.iso(opened + t - 0.4), "strike": 97000.5, "fee_multiplier": 1,
                                      "quotes": {"up": {"bid": 0.41, "ask": 0.43, "bid_size": 5, "ask_size": 0},
                                                 "down": {"bid": 0.55, "ask": 0.58, "bid_size": 3, "ask_size": 9}},
                                      "settlement": {"up": 1}},
                           "reference": {"price": 97012.25, "observed_at": ex.iso(opened + t - 0.2), "source": "x"},
                           "model": {"candidate_features": {"values": {f: (i + t) / 100 for i, f in enumerate(feats[:-1])}},
                                     "secret_weights": [1, 2]},
                           "account": {"token": "secret-example"}}
                db.execute("INSERT INTO predictions(id,mode,ticker,timestamp,probability_up,payload,settlement_up) "
                           "VALUES (?,?,?,?,?,?,1)", (rid, ex.sc.MODE, tk, ex.iso(opened + t), 0.5 + t / 2000,
                                                      json.dumps(payload)))
            db.execute("INSERT INTO predictions(id,mode,ticker,timestamp,probability_up,payload) VALUES (?,?,?,?,?,?)",
                       (rid + 1000, ex.sc.MODE, tk, ex.iso(opened + 900), 0.9, "AFTER CLOSE"))


def lines(path):
    with gzip.open(path, "rt") as f:
        return [json.loads(x) for x in f]


def test_snapshot_reproduces_quote_export_exactly_and_drops_everything_else(tmp_path):
    src = tmp_path / "journal.db"
    journal(src)
    full = tmp_path / "full.gz"
    ex.quote_paths(src, full, LO, HI)
    out = tmp_path / "snap.sqlite3"
    report = snap.build(src, out, LO, HI, pause=0)
    assert report["markets"] == 2 and report["prediction_rows"] == 2 * len(range(0, 900, 7))
    assert hashlib.sha256(out.read_bytes()).hexdigest() == report["snapshot_sha256"]
    assert not any(Path(str(out) + s).exists() for s in ("-wal", "-shm", "-journal", ".tmp"))

    def snapshot_reader(path):
        return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True))
    from_snap = tmp_path / "snap.gz"
    ex.quote_paths(out, from_snap, LO, HI, source_reader=snapshot_reader, fail_on_catalog_limit=True)
    assert lines(from_snap) == lines(full) and lines(full)
    with sqlite3.connect(out) as db:
        dump = "\n".join(db.iterdump())
    for leaked in ("secret-example", "secret_weights", "settlement", "AFTER CLOSE", "source"):
        assert leaked not in dump


def test_phase_must_have_ended_and_development_precedes_prospective():
    class Plan:
        spans = {"fit": (LO, HI), "calibration": (HI, HI + 900), "prospective": (HI + 1800, HI + 2700)}
    with pytest.raises(SystemExit):
        snap.phase_window(Plan, "fit", HI - 1)
    assert snap.phase_window(Plan, "fit", HI) == (LO, HI)
    with pytest.raises(SystemExit):
        snap.phase_window(Plan, "calibration", HI + 1800)
    with pytest.raises(SystemExit):
        snap.phase_window(Plan, "prospective", HI + 2699)


def test_existing_output_is_refused(tmp_path):
    src = tmp_path / "journal.db"
    journal(src)
    (tmp_path / "x.sqlite3").write_text("")
    with pytest.raises(SystemExit):
        snap.build(src, tmp_path / "x.sqlite3", LO, HI, pause=0)


def test_slim_keeps_types_and_tolerates_bad_payloads():
    assert snap.slim("not json") == "{}" and snap.slim(None) == "{}" and snap.slim("[1]") == "{}"
    s = json.loads(snap.slim(json.dumps({"market": {"strike": 1, "quotes": {"up": {"bid": None}}}, "x": 1})))
    assert s == {"market": {"strike": 1, "quotes": {"up": {"bid": None}}}}



def test_nonindexed_catalog_is_refused_and_malformed_features_are_ignored(tmp_path):
    src = tmp_path / "journal.db"
    journal(src)
    with sqlite3.connect(src) as db:
        db.execute("DROP INDEX btc_engine_contracts_close")
    out = tmp_path / "snapshot.db"
    with pytest.raises(ValueError, match="range index"):
        snap.build(src, out, LO, HI, pause=0)
    assert not out.exists()
    assert snap.slim('{"model":{"candidate_features":[1]},"market":{"strike":42}}') == '{"market":{"strike":42}}'
