"""BTC derivatives context collector (read-only public market data; research only, never trades).

Engine F input: perpetual funding rates, open interest, mark/index prices and filled liquidations from venues that
are lawfully reachable from the server (Kraken Futures, Deribit, OKX). Binance answers HTTP 451 (restricted
location) and is not used. Rows go to ~/dual-ai-alerts/derivatives/derivatives.sqlite3 (own file, WAL mode, bounded
retention) and a small derivatives_latest.json snapshot. Missing or failed reads are recorded as gaps, never filled.
"""
import json
import os
import sqlite3
import time
from pathlib import Path
from urllib.request import Request, urlopen

BASE = Path(os.environ.get("DERIV_HOME", str(Path.home() / "dual-ai-alerts" / "derivatives")))
DB = BASE / "derivatives.sqlite3"
LATEST = BASE / "derivatives_latest.json"
FAST_S, SLOW_S = 10.0, 30.0
TIMEOUT_S = 5.0
RETENTION_DAYS = 30
UA = "btc-research-collector/1.0"
URLS = {
    "kraken": "https://futures.kraken.com/derivatives/api/v3/tickers/PF_XBTUSD",
    "deribit": "https://www.deribit.com/api/v2/public/get_book_summary_by_instrument?instrument_name=BTC-PERPETUAL",
    "okx_oi": "https://www.okx.com/api/v5/public/open-interest?instId=BTC-USDT-SWAP",
    "okx_funding": "https://www.okx.com/api/v5/public/funding-rate?instId=BTC-USDT-SWAP",
    "okx_liq": "https://www.okx.com/api/v5/public/liquidation-orders?instType=SWAP&uly=BTC-USDT&state=filled&limit=100",
}


def num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and abs(v) != float("inf") else None


def parse_kraken(d):
    t = (d or {}).get("ticker") or {}
    return {"venue": "kraken_PF_XBTUSD", "mark": num(t.get("markPrice")), "index_px": num(t.get("indexPrice")),
            # relativeFundingRate is comparable with Deribit/OKX; Kraken's 'fundingRate' is an absolute amount
            "funding": num(t.get("relativeFundingRate")), "open_interest": num(t.get("openInterest")),
            "oi_unit": "contracts"}


def parse_deribit(d):
    r = ((d or {}).get("result") or [{}])[0]
    return {"venue": "deribit_BTC-PERPETUAL", "mark": num(r.get("mark_price")),
            "index_px": num(r.get("estimated_delivery_price")), "funding": num(r.get("current_funding")),
            "open_interest": num(r.get("open_interest")), "oi_unit": "usd"}


def parse_okx(oi, funding):
    o = ((oi or {}).get("data") or [{}])[0]
    f = ((funding or {}).get("data") or [{}])[0]
    return {"venue": "okx_BTC-USDT-SWAP", "mark": None, "index_px": None, "funding": num(f.get("fundingRate")),
            "open_interest": num(o.get("oiCcy")), "oi_unit": "btc"}


def parse_okx_liquidations(d):
    out = []
    for block in (d or {}).get("data") or []:
        for x in block.get("details") or []:
            ts, sz, px = num(x.get("ts")), num(x.get("sz")), num(x.get("bkPx"))
            if ts is None or sz is None or px is None or x.get("side") not in ("buy", "sell"):
                continue
            # side = the liquidation order's side: 'buy' closes a liquidated SHORT, 'sell' closes a liquidated LONG
            out.append(("okx_BTC-USDT-SWAP", ts / 1000.0, x["side"], x.get("posSide"), sz, px))
    return out


def fetch(url):
    try:
        with urlopen(Request(url, headers={"User-Agent": UA, "Accept": "application/json"}), timeout=TIMEOUT_S) as r:
            return json.loads(r.read() or b"{}"), None
    except Exception as exc:  # noqa: BLE001 - a failed read is a gap, never fatal
        return None, f"{type(exc).__name__}"


def open_db(path=None):
    db = sqlite3.connect(path or DB, timeout=10)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE IF NOT EXISTS deriv_snapshots(ts REAL, venue TEXT, mark REAL, index_px REAL, funding REAL,"
               " open_interest REAL, oi_unit TEXT, PRIMARY KEY(venue, ts))")
    db.execute("CREATE TABLE IF NOT EXISTS liquidations(venue TEXT, ts REAL, side TEXT, pos_side TEXT, size REAL,"
               " price REAL, received_ts REAL, PRIMARY KEY(venue, ts, side, size, price))")
    db.execute("CREATE TABLE IF NOT EXISTS gaps(ts REAL, source TEXT, error TEXT)")
    db.commit()
    return db


def store(db, now, snaps, liqs, gaps):
    try:
        db.executemany("INSERT OR IGNORE INTO deriv_snapshots VALUES (?,?,?,?,?,?,?)",
                       [(now, s["venue"], s["mark"], s["index_px"], s["funding"], s["open_interest"], s["oi_unit"])
                        for s in snaps])
        db.executemany("INSERT OR IGNORE INTO liquidations VALUES (?,?,?,?,?,?,?)", [(*x, now) for x in liqs])
        db.executemany("INSERT INTO gaps VALUES (?,?,?)", [(now, s, e) for s, e in gaps])
        db.commit()
        return True
    except sqlite3.Error:
        try:
            db.rollback()
        except sqlite3.Error:
            pass
        return False


def run():
    BASE.mkdir(parents=True, exist_ok=True)
    db, next_slow, last_prune = open_db(), 0.0, 0.0
    latest = {}
    while True:
        now = time.time()
        snaps, liqs, gaps = [], [], []
        for name, parser in (("kraken", parse_kraken), ("deribit", parse_deribit)):
            d, err = fetch(URLS[name])
            if err:
                gaps.append((name, err))
            else:
                snaps.append(parser(d))
        if now >= next_slow:
            next_slow = now + SLOW_S
            oi, e1 = fetch(URLS["okx_oi"])
            fr, e2 = fetch(URLS["okx_funding"])
            if e1 or e2:
                gaps.append(("okx", e1 or e2))
            else:
                snaps.append(parse_okx(oi, fr))
            lq, e3 = fetch(URLS["okx_liq"])
            if e3:
                gaps.append(("okx_liq", e3))
            else:
                liqs = parse_okx_liquidations(lq)
        store(db, now, snaps, liqs, gaps)
        for s in snaps:
            latest[s["venue"]] = dict(s, ts=now)
        try:
            tmp = LATEST.with_suffix(".tmp")
            tmp.write_text(json.dumps({"generated_at": now, "venues": latest, "gaps": [g[0] for g in gaps]}))
            os.replace(tmp, LATEST)
        except OSError:
            pass
        if now - last_prune > 3600:
            try:
                cut = now - RETENTION_DAYS * 86400
                db.execute("DELETE FROM deriv_snapshots WHERE ts < ?", (cut,))
                db.execute("DELETE FROM liquidations WHERE ts < ?", (cut,))
                db.execute("DELETE FROM gaps WHERE ts < ?", (cut,))
                db.commit()
                last_prune = now
            except sqlite3.Error:
                db.rollback()
        time.sleep(max(1.0, FAST_S - (time.time() - now)))


if __name__ == "__main__":
    run()
