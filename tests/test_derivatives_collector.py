"""Derivatives context collector: parsing of the public responses, gaps never filled, WAL storage."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import derivatives_collector as dc  # noqa: E402

KRAKEN = {"result": "success", "ticker": {"symbol": "PF_XBTUSD", "markPrice": 60059.84, "indexPrice": 60061.2,
                                          "fundingRate": 0.8073, "relativeFundingRate": 1.3439e-05,
                                          "openInterest": 2611.53}}
DERIBIT = {"result": [{"instrument_name": "BTC-PERPETUAL", "mark_price": 60072.37, "estimated_delivery_price": 60070.1,
                       "current_funding": 4.806e-5, "open_interest": 840666230}]}
OKX_OI = {"code": "0", "data": [{"instId": "BTC-USDT-SWAP", "oiCcy": "33206.66", "oiUsd": "1996720039.01"}]}
OKX_FUND = {"code": "0", "data": [{"instId": "BTC-USDT-SWAP", "fundingRate": "0.0000529308110303"}]}
OKX_LIQ = {"code": "0", "data": [{"details": [
    {"bkPx": "60163.5", "posSide": "short", "side": "buy", "sz": "0.83", "ts": "1796189408453"},
    {"bkPx": "x", "posSide": "long", "side": "sell", "sz": "1", "ts": "1796189408000"}]}]}


def test_parsers_map_public_fields_and_reject_malformed_values():
    assert dc.parse_kraken(KRAKEN) == {"venue": "kraken_PF_XBTUSD", "mark": 60059.84, "index_px": 60061.2,
                                       "funding": 1.3439e-05, "open_interest": 2611.53, "oi_unit": "contracts"}
    d = dc.parse_deribit(DERIBIT)
    assert d["funding"] == 4.806e-5 and d["oi_unit"] == "usd"
    o = dc.parse_okx(OKX_OI, OKX_FUND)
    assert o["open_interest"] == 33206.66 and abs(o["funding"] - 5.29308110303e-05) < 1e-12
    liq = dc.parse_okx_liquidations(OKX_LIQ)
    assert liq == [("okx_BTC-USDT-SWAP", 1796189408.453, "buy", "short", 0.83, 60163.5)]   # malformed row dropped
    assert dc.parse_kraken({})["mark"] is None and dc.num("nan") is None


def test_storage_is_wal_deduplicated_and_records_gaps(tmp_path):
    db = dc.open_db(tmp_path / "d.sqlite3")
    assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    liq = dc.parse_okx_liquidations(OKX_LIQ)
    assert dc.store(db, 100.0, [dc.parse_kraken(KRAKEN)], liq, [("deribit", "URLError")])
    assert dc.store(db, 110.0, [], liq, [])                                   # same liquidation again: not doubled
    assert db.execute("SELECT COUNT(*) FROM liquidations").fetchone()[0] == 1
    assert db.execute("SELECT source, error FROM gaps").fetchall() == [("deribit", "URLError")]
    assert db.execute("SELECT COUNT(*) FROM deriv_snapshots").fetchone()[0] == 1
