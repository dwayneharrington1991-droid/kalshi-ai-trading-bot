"""FIRST 6 MIN development export: bounded to before the v1 freeze, point-in-time, labels from candles."""
import gzip
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import export_first6_dev as ex  # noqa: E402
import research_first6_price as price  # noqa: E402

OPEN = datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc)


def _journal(path):
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE feed_observations (source TEXT,timestamp TEXT,payload TEXT,PRIMARY KEY(source,timestamp))")
    db.execute("CREATE TABLE btc_candles (source TEXT,start INTEGER,payload TEXT,first_received_at TEXT,PRIMARY KEY(source,start))")
    db.execute("CREATE INDEX btc_candles_start ON btc_candles(start DESC)")
    o = int(OPEN.timestamp())
    for i in range(-70, 8):
        s = o + 60 * i
        received = datetime.fromtimestamp(s + 61, timezone.utc).isoformat()
        db.execute("INSERT INTO btc_candles VALUES (?,?,?,?)",
                   (ex.CANDLE_SOURCES[0], s, json.dumps({"open": "60000", "high": "60100", "low": "59900",
                                                         "close": str(60000 + i), "volume": "1"}),
                    received))
    for k, sec in enumerate((-130, -60, -1, 0, 5)):          # -130 outside, 5 after the open: both excluded
        stamp = (OPEN + timedelta(seconds=sec)).isoformat()
        db.execute("INSERT INTO feed_observations VALUES (?,?,?)", ("Coinbase BTC/USD stream", stamp, json.dumps(
            {"data": {"event_time": (OPEN + timedelta(seconds=sec - 0.05)).isoformat(), "quote_received_at": stamp,
                      "bid": 1.0 + k, "ask": 2.0 + k, "bid_size": 0.1, "ask_size": 0.2, "price": 1.5}})))
    db.execute("INSERT INTO feed_observations VALUES (?,?,?)", ("Kraken spot", (OPEN - timedelta(seconds=3)).isoformat(),
               json.dumps({"data": {"observed_at": "x", "bid": 1, "ask": 2, "depth_bid_btc": 5, "depth_ask_btc": 4,
                                    "depth_imbalance": 0.11, "candles": [{"start": "1"}] * 700}})))
    db.commit()


def test_market_row_is_point_in_time_with_independent_label(tmp_path):
    _journal(tmp_path / "j.db")
    db = sqlite3.connect(tmp_path / "j.db")
    row = ex.market(db, OPEN, ex.candles_by_start(db, 0, 10 ** 12))
    assert len(row["candles"]) == 65 and row["candles"][-1]["start"] == int(OPEN.timestamp()) - 60
    assert row["candles"][-1]["received_after_open"] is True          # stored receipt 1 s after the open is flagged
    assert row["label"]["reference_open"] == 59999.0 and row["label"]["reference_6m"] == 60005.0
    assert row["label"]["outcome"] == "UP"
    quotes = row["quotes"]["Coinbase BTC/USD stream"]
    assert [q["bid"] for q in quotes] == [2.0, 3.0, 4.0]               # (-120 s, open]: -60, -1 and the open itself
    assert all(q["row_timestamp"] <= OPEN.isoformat() for q in quotes)
    assert row["kraken_depth"][0]["depth_imbalance"] == 0.11 and "candles" not in row["kraken_depth"][0]


def test_export_refuses_reserved_windows_and_existing_output(tmp_path):
    _journal(tmp_path / "j.db")
    with pytest.raises(SystemExit, match="v1 freeze"):
        ex.export(tmp_path / "j.db", tmp_path / "o", until=ex.FREEZE + timedelta(minutes=15))
    m = ex.export(tmp_path / "j.db", tmp_path / "o", since=OPEN, until=OPEN + timedelta(minutes=15))
    assert m["counts"]["markets"] == 1 and m["counts"]["labelled"] == 1 and m["reserved_markets_excluded"] == 0
    rows = [json.loads(x) for x in gzip.open(tmp_path / "o" / "markets.jsonl.gz", "rt")]
    assert rows[0]["market_id"] == f"KXBTC15M@{OPEN.isoformat()}"
    with pytest.raises(SystemExit, match="already exists"):
        ex.export(tmp_path / "j.db", tmp_path / "o", since=OPEN, until=OPEN + timedelta(minutes=15))


def test_export_ignores_other_sources_and_quarantines_conflicting_coinbase_bars(tmp_path):
    path = tmp_path / "j.db"
    _journal(path)
    start = int(OPEN.timestamp()) - 60
    with sqlite3.connect(path) as db:
        receipt = (OPEN + timedelta(seconds=1)).isoformat()
        data = json.dumps({"open": 1, "high": 1, "low": 1, "close": 1, "volume": 1})
        db.execute("INSERT INTO btc_candles VALUES (?,?,?,?)", ("A unrelated exchange", start, data, receipt))
        assert ex.candles_by_start(db, start, start)[start][2] == ex.CANDLE_SOURCES[0]
        db.execute("INSERT INTO btc_candles VALUES (?,?,?,?)", (ex.CANDLE_SOURCES[1], start, data, receipt))
        assert start not in ex.candles_by_start(db, start, start)
        later = (OPEN + timedelta(seconds=2)).isoformat()
        db.execute("UPDATE btc_candles SET first_received_at=? WHERE source=? AND start=?",
                   (later, ex.CANDLE_SOURCES[1], start))
        assert ex.candles_by_start(db, start, start)[start][1:] == (receipt, ex.CANDLE_SOURCES[0])


def test_export_rounds_an_unaligned_start_forward_and_creates_private_directory(tmp_path):
    path = tmp_path / "j.db"
    _journal(path)
    out = tmp_path / "o"
    manifest = ex.export(path, out, since=OPEN + timedelta(seconds=1), until=OPEN + timedelta(minutes=30))
    assert manifest["window"][0] == (OPEN + timedelta(minutes=15)).isoformat()
    assert manifest["counts"]["markets"] == 1
    assert out.stat().st_mode & 0o777 == 0o700


def test_source_aware_export_is_accepted_by_price_research(tmp_path):
    journal = tmp_path / "j?query.db"
    _journal(journal)
    before = price._digest(journal)
    out = tmp_path / "o"
    ex.export(journal, out, since=OPEN, until=OPEN + timedelta(minutes=15))
    protected = tmp_path / "protected.json"
    protected.write_text(json.dumps({key: [ex.FREEZE.isoformat()] for key in price.PROTECTED_PROGRAMS}))
    [row] = price.load_export(out, price._digest(out / "MANIFEST.json"), protected, price._digest(protected))
    assert row["y"] == 1
    assert row["label_at"] == OPEN + timedelta(minutes=6, seconds=1)
    assert row["features"]["return_1m"] > 0
    assert price._digest(journal) == before
