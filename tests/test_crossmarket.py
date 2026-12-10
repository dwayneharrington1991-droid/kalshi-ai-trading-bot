"""Cross-market inputs: strict parsing, receipt-time freshness, no forward fill beyond the bound, no invented data."""
import math
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "scripts"))
from src.signals_display import crossmarket as xm  # noqa: E402
import crossmarket_service as svc  # noqa: E402

T0 = 1_796_000_000.0


def _msg(ts, tickers):
    return {"channel": "ticker", "timestamp": ts, "events": [{"type": "update", "tickers": tickers}]}


def test_parse_accepts_nanosecond_timestamps_and_rejects_bad_rows():
    m = _msg("2026-11-29T17:00:00.123456789Z", [
        {"product_id": "ETH-USD", "price": "3000.5", "best_bid": "3000.4", "best_ask": "3000.6"},
        {"product_id": "ETH-USD", "price": "nan"}, {"product_id": "ETH-USD", "price": "-1"},
        {"product_id": "AAPL", "price": "1"}, {"product_id": "SOL-USD"}])
    rec = 1_795_971_600.2
    rows = xm.parse_ticker(m, rec)
    assert len(rows) == 1 and rows[0][0] == "ETH-USD" and abs(rows[0][4] - 1_795_971_600.123456) < 1e-5
    assert xm.parse_ticker(_msg("2026-11-29T17:00:00", m["events"][0]["tickers"]), rec) == []   # no timezone
    assert xm.parse_ticker(m, rec - 5) == []                                                   # event after receipt
    assert xm.parse_ticker({"channel": "heartbeats"}, rec) == []


def test_price_at_never_forward_fills_beyond_the_bound_or_uses_later_receipts():
    rows = [(0, 100.0, T0), (1, 101.0, T0 + 1), (30, 103.0, T0 + 30)]
    assert xm.price_at(rows, T0 + 5) == 101.0
    assert xm.price_at(rows, T0 + 20) is None                 # 19 s stale > 10 s bound
    assert xm.price_at(rows, T0 + 0.5) == 100.0               # the T0+1 receipt is not visible yet
    assert xm.price_at(rows, T0 - 1) is None


def test_features_are_causal_and_none_when_unavailable():
    series = {p: [(i, 100.0 * (1.001 if p == "BTC-USD" and i >= 300 else 1.0), T0 + i) for i in range(301)]
              for p in ("BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD")}
    f = xm.features(series, T0 + 300)
    assert math.isclose(f["xm_btc_minus_eth_5s"], math.log(1.001)) and f["xm_eth_ret_5s"] == 0.0
    assert f["xm_bnb_ret_60s"] is None and f["xm_btc_minus_paxg_60s"] is None     # never invented
    assert f["xm_alt_mean_ret_60s"] == 0.0 and f["xm_alt_agree_btc_60s"] == 0.0
    later = dict(series); later["ETH-USD"] = series["ETH-USD"] + [(400, 200.0, T0 + 400)]
    assert xm.features(later, T0 + 300) == f                  # a receipt after the cutoff changes nothing


def test_writer_stores_only_updated_products_with_receipt_times(tmp_path):
    db = svc.open_db(tmp_path / "x.db")
    st = svc.State()
    st.apply([("ETH-USD", 3000.0, 2999.9, 3000.1, T0 - .2, T0), ("ETH-USD", 3001.0, None, None, T0 + .1, T0 + .3)])
    st.coverage.append(("START", T0 - 10))
    assert svc.flush(db, st, int(T0) - 1) == 1 and svc.flush(db, st, int(T0)) == 0
    assert db.execute("SELECT ts FROM cross_seconds").fetchone()[0] == int(T0 + .3)       # receipt second
    assert db.execute("SELECT product, price, updates, received_ts FROM cross_seconds").fetchall() == [("ETH-USD", 3001.0, 2, T0 + .3)]
    assert db.execute("SELECT event FROM cross_coverage").fetchall() == [("START",)]


def test_export_reads_only_receipts_at_or_before_the_cutoff(tmp_path):
    import json
    from datetime import datetime, timezone
    import export_crossmarket_features as ex
    opens = datetime.fromtimestamp(T0, timezone.utc).isoformat()
    a = sqlite3.connect(tmp_path / "a.db")
    a.execute("CREATE TABLE openings(ticker, opens_at, kind)"); a.execute("CREATE TABLE outcomes7(ticker, outcome)")
    a.execute("INSERT INTO openings VALUES('T', ?, 'READY')", (opens,)); a.execute("INSERT INTO outcomes7 VALUES('T','UP')"); a.commit()
    db = svc.open_db(tmp_path / "x.db")
    db.execute("INSERT INTO cross_coverage VALUES('START', ?)", (T0 - 1000,))
    for i in range(-310, 1):
        db.execute("INSERT INTO cross_seconds VALUES(?, 'BTC-USD', 100, NULL, NULL, ?, ?, 1)", (int(T0) + i, T0 + i, T0 + i))
    db.execute("INSERT INTO cross_seconds VALUES(?, 'ETH-USD', 999, NULL, NULL, ?, ?, 1)", (int(T0), T0, T0 + 0.5))  # received late
    db.commit()
    assert ex.run(tmp_path / "a.db", tmp_path / "x.db", tmp_path / "o.jsonl") == 1
    row = json.loads((tmp_path / "o.jsonl").read_text())
    assert row["label"] == "UP" and row["btc_complete"] and row["features"]["xm_eth_ret_5s"] is None
