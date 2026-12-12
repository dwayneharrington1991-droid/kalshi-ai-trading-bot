"""Engine I additional-venue trade collector: parsers (taker side), per-second aggregation, bounded storage."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import xvenue_collector as xv  # noqa: E402


def test_parsers_and_taker_side():
    okx = {"arg": {"channel": "trades"}, "data": [{"ts": "1700000000123", "px": "60000.5", "sz": "0.01", "side": "sell"}]}
    assert xv.parse("okx", okx) == [(1700000000.123, 60000.5, 0.01, "sell")]
    bs = {"event": "trade", "data": {"microtimestamp": "1700000000500000", "price": 60001, "amount": 0.2, "type": 0}}
    assert xv.parse("bitstamp", bs) == [(1700000000.5, 60001.0, 0.2, "buy")]
    assert xv.parse("bitstamp", {"event": "bts:subscription_succeeded"}) == []
    bu = {"e": "trade", "T": 1700000000999, "p": "60002", "q": "0.5", "m": True}
    assert xv.parse("binanceus", bu) == [(1700000000.999, 60002.0, 0.5, "sell")]   # buyer maker -> taker sold
    assert xv.parse("okx", {"data": [{"ts": "x"}]}) == []


def test_aggregation_and_storage(tmp_path):
    a = xv.Agg()
    a.add("okx", [(10.0, 100.0, 1.0, "buy"), (10.2, 102.0, 3.0, "sell")], 10.5)
    rows = a.flush(11.0)
    assert rows == [(11.0, "okx", 102.0, 101.5, 1.0, 3.0, 2, 0.5)]
    assert a.flush(12.0) == []                                  # nothing traded -> no row (gap visible)
    db = xv.open_db(tmp_path / "x.sqlite3")
    db.executemany("INSERT INTO xv_seconds VALUES (?,?,?,?,?,?,?,?)", rows)
    db.commit()
    assert db.execute("SELECT COUNT(*) FROM xv_seconds").fetchone()[0] == 1


def test_kraken_trade_update_parsed_and_snapshot_ignored():
    import xvenue_collector as XC
    msg = {"channel": "trade", "type": "update", "data": [
        {"symbol": "BTC/USD", "side": "buy", "price": 47500.5, "qty": 0.02, "timestamp": "2026-12-12T23:45:01.250000Z"}]}
    rows = XC.parse("kraken", msg)
    assert len(rows) == 1 and rows[0][1] == 47500.5 and rows[0][2] == 0.02 and rows[0][3] == "buy"
    assert XC.parse("kraken", {**msg, "type": "snapshot"}) == []
    assert XC.parse("kraken", {"channel": "heartbeat"}) == []
