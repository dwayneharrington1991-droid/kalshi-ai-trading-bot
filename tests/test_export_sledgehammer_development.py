import gzip
import json
from pathlib import Path
import sqlite3
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import export_sledgehammer_development as ex


def wal(path, schema):
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(schema)


def lines(path):
    with gzip.open(path, "rt") as f:
        return [json.loads(line) for line in f]


def test_public_quote_export_excludes_protected_market_and_exact_close(tmp_path):
    lo, hi = ex.epoch(ex.CUTOFF) - 900, ex.epoch(ex.CUTOFF)
    ticker, protected = "KXBTC15M-TEST-00", "KXBTC15M-TEST-15"
    journal = tmp_path / "predictions.db"
    wal(journal, """
        CREATE TABLE btc_engine_contracts(ticker,closes_at,mode);
        CREATE INDEX close_ts ON btc_engine_contracts(closes_at,mode);
        CREATE TABLE predictions(timestamp,probability_up,payload,mode,ticker);
        CREATE INDEX quote_time ON predictions(ticker,mode,timestamp);
    """)
    with sqlite3.connect(journal) as db:
        db.executemany("INSERT INTO btc_engine_contracts VALUES(?,?,?)",
                       [(ticker, ex.iso(hi), ex.sc.MODE), (protected, ex.iso(hi+900), ex.sc.MODE)])
        public = {"market": {"observed_at": ex.iso(lo), "fee_multiplier": 1,
                             "quotes": {"up": {"bid": .4, "ask": .41, "bid_size": 2, "ask_size": 2}}},
                  "account": {"token": "secret-example"}}
        db.executemany("INSERT INTO predictions VALUES(?,?,?,?,?)", [
            (ex.iso(lo), .6, json.dumps(public), ex.sc.MODE, ticker),
            (ex.iso(hi), .6, "PROTECTED INVALID JSON", ex.sc.MODE, ticker),
            (ex.iso(hi), .6, "PROTECTED INVALID JSON", ex.sc.MODE, protected),
        ])
    out = tmp_path / "rows.gz"
    eligible, count = ex.quote_paths(journal, out, lo, hi)
    assert eligible == {ticker: (lo, hi)} and count == 1
    record, = lines(out)
    assert record["outcome"] is None and record["fee_multiplier"] == 1
    assert record["rows"][0][record["cols"].index("ub")] == .4
    assert "secret-example" not in json.dumps(record)


def test_ledger_and_master_allowlist_preserve_private_fields_and_protected_rows(tmp_path, monkeypatch):
    lo, hi = ex.epoch(ex.CUTOFF) - 900, ex.epoch(ex.CUTOFF)
    tk = "KXBTC15M-TEST-00"
    ledger = tmp_path / "scalp.db"
    wal(ledger, "CREATE TABLE events(id INTEGER PRIMARY KEY,ts,kind,book,ticker,side,qty,price,fee,net,detail);")
    with sqlite3.connect(ledger) as db:
        db.executemany("INSERT INTO events VALUES(?,?,?,?,?,?,?,?,?,?,?)", [
            (1, lo + 10, "SHADOW_TGT_SIGNAL", "TARGET_SCALP_SHADOW", tk, "UP", 1, .4, None, None, '{"target":0.5,"secret":"a"}'),
            (2, lo + 30, "SHADOW_TGT_EXIT", "TARGET_SCALP_SHADOW", tk, "UP", 1, .51, None, .07, '{"signal_id":1,"reason":"TARGET REACHED","secret":"a"}'),
            (3, lo + 30, "MANUAL_SELL", "manual", tk, "UP", 1, .51, None, .07, "PRIVATE"),
            (4, hi, "SHADOW_TGT_EXIT", "TARGET_SCALP_SHADOW", tk, "UP", 1, .51, None, .07, "INVALID PROTECTED"),
        ])
    out = tmp_path / "paper.gz"
    queries = []
    original_rows = ex.rows

    def track_rows(db, sql, args, **kwargs):
        queries.append(sql)
        return original_rows(db, sql, args, **kwargs)

    monkeypatch.setattr(ex, "rows", track_rows)
    assert ex.paper_events(ledger, out, {tk: (lo, hi)}) == {"rows": 2, "scan_complete": True}
    records = lines(out)
    assert [r["id"] for r in records] == [1, 2] and records[1]["signal_id"] == 1
    assert "secret" not in json.dumps(records)
    assert sum("json_extract(detail" in query for query in queries) == 1
    snap = tmp_path / "meta.jsonl"
    snap.write_text(json.dumps({"ts":lo+30,"ticker":tk,"sides":{"UP":{"bid":.4,"scores":{"tox":.7,"credential":4}}}}, separators=(",", ":"))
                    + f'\n{{"ts":{hi},"sides":INVALID}}\n')
    out = tmp_path / "master.gz"
    assert ex.master_rows(snap, out, {tk: (lo, hi)})["rows"] == 1
    assert lines(out)[0]["sides"]["UP"]["scores"] == {"tox": .7, "chart2": None, "mom": None, "flow": None}


def test_cross_export_enforces_both_event_window_and_receipt_boundary(tmp_path):
    lo, hi = 1000, 1900
    source = tmp_path / "cross.db"
    wal(source, """CREATE TABLE cross_seconds(ts INTEGER,product TEXT,price REAL,bid REAL,ask REAL,
                  event_ts REAL,received_ts REAL,updates INTEGER, PRIMARY KEY(product,ts)) WITHOUT ROWID;""")
    with sqlite3.connect(source) as db:
        db.executemany("INSERT INTO cross_seconds VALUES(?,?,?,?,?,?,?,?)", [
            (1000, "BTC-USD", 20, 19, 21, 999, 1000.2, 2),
            (1899, "BTC-USD", 25, 24, 26, 1899, 1900, 1),
            (1500, "PRIVATE", 2, 1, 3, 1500, 1500, 1),
            (1900, "BTC-USD", 26, 25, 27, 1900, 1901, 1),
        ])
    out = tmp_path / "cross.gz"
    assert ex.csv_feed(source, out, "cross_seconds", ex.CROSS_FIELDS, "ts", "product", ex.PRODUCTS, lo, hi) == 1


def test_read_only_mode_and_nonindexed_scan_refusal(tmp_path):
    source = tmp_path / "db"
    wal(source, "CREATE TABLE x(ts);")
    with ex.reader(source) as db:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            db.execute("INSERT INTO x VALUES(1)")
        with pytest.raises(ValueError, match="range index"):
            ex.rows(db, "SELECT * FROM x WHERE ts>?", (0,))


def test_registered_snapshot_export_validates_digest_scope_and_public_projection(tmp_path):
    import export_sledgehammer_registered_quotes as fresh
    from research_sledgehammer_cohort import Registry

    lo = ex.epoch("2026-12-08T00:00:00+00:00")
    hi = lo + 900
    plan = Registry("registered", {"fit": (lo, hi), "prospective": (hi + 900, hi + 1800)}, lo)
    source = tmp_path / "snapshot.db"
    with sqlite3.connect(source) as db:
        db.executescript("""
            CREATE TABLE btc_engine_contracts(ticker,closes_at,mode);
            CREATE INDEX close_ts ON btc_engine_contracts(closes_at,mode);
            CREATE TABLE predictions(timestamp,probability_up,payload,mode,ticker);
            CREATE INDEX quote_time ON predictions(ticker,mode,timestamp);
        """)
        ticker = "KXBTC15M-REGISTERED"
        db.execute("INSERT INTO btc_engine_contracts VALUES (?,?,?)", (ticker, ex.iso(hi), ex.sc.MODE))
        payload = {"market": {"observed_at": ex.iso(lo), "fee_multiplier": 1},
                   "private_field": "not in the allowlist"}
        db.executemany("INSERT INTO predictions VALUES (?,?,?,?,?)",
                       [(ex.iso(lo), 0.5, json.dumps(payload), ex.sc.MODE, ticker),
                        (ex.iso(hi), 0.5, "INVALID DATA OUTSIDE THE WINDOW", ex.sc.MODE, ticker)])
    sha = fresh.digest(source)
    out = tmp_path / "registered"
    with pytest.raises(ValueError, match="still sealed"):
        fresh.export(source, sha, plan, "prospective", out, now=lambda: hi)
    with pytest.raises(ValueError, match="checksum"):
        fresh.export(source, "wrong", plan, "fit", out, now=lambda: hi)
    with pytest.raises(ValueError, match="must precede"):
        fresh.export(source, sha, plan, "fit", out, now=lambda: hi + 900)
    assert not out.exists()
    report = fresh.export(source, sha, plan, "fit", out, now=lambda: hi)
    assert report["markets"] == report["quote_rows"] == 1
    assert report["manifest_sha256"] == fresh.digest(out / "manifest.json")
    assert fresh.digest(source) == sha
    market, = lines(out / "kalshi.jsonl.gz")
    assert len(market["rows"]) == 1 and "allowlist" not in str(market)
