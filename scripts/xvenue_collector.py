"""Engine I: additional-venue BTC trade collector (read-only public market data; research only, never trades).

Trades only (no order books, low CPU) from venues lawfully reachable from the server: OKX spot BTC-USDT, Bitstamp
BTC/USD, Binance.US BTC/USD, Kraken BTC/USD (90219). Bybit (403) and Binance global (451) refuse this location and are not used; no
workaround is attempted. Every second, one row per venue: last price, VWAP, taker buy / sell BTC, trade count, and
the worst exchange-to-receipt latency in that second, to ~/dual-ai-alerts/xvenue/xvenue.sqlite3 (own WAL file,
bounded retention). A disconnected venue simply writes no rows (gaps are visible, never filled).
Used for lead-lag / price discovery research against Coinbase, Kraken and Kalshi.
"""
import asyncio
import json
import os
import sqlite3
import time
from pathlib import Path

BASE = Path(os.environ.get("XVENUE_HOME", str(Path.home() / "dual-ai-alerts" / "xvenue")))
DB = BASE / "xvenue.sqlite3"
RETENTION_DAYS = 14
VENUES = {
    "okx": ("wss://ws.okx.com:8443/ws/v5/public",
            {"op": "subscribe", "args": [{"channel": "trades", "instId": "BTC-USDT"}]}),
    "bitstamp": ("wss://ws.bitstamp.net", {"event": "bts:subscribe", "data": {"channel": "live_trades_btcusd"}}),
    "binanceus": ("wss://stream.binance.us:9443/ws/btcusd@trade", None),
    # Kraken v2 public trade channel (90219). Only live "update" messages are used; "snapshot" is ignored.
    "kraken": ("wss://ws.kraken.com/v2",
               {"method": "subscribe", "params": {"channel": "trade", "symbol": ["BTC/USD"]}}),
}


def parse(venue, m):
    """-> list of (exchange_ts_seconds, price, size_btc, taker_side 'buy'|'sell')."""
    out = []
    try:
        if venue == "okx":
            for t in m.get("data") or []:
                out.append((int(t["ts"]) / 1000.0, float(t["px"]), float(t["sz"]), t["side"]))
        elif venue == "bitstamp":
            if m.get("event") == "trade":
                d = m["data"]
                out.append((int(d["microtimestamp"]) / 1e6, float(d["price"]), float(d["amount"]),
                            "buy" if int(d["type"]) == 0 else "sell"))
        elif venue == "kraken":
            if m.get("channel") == "trade" and m.get("type") == "update":
                from datetime import datetime
                for d in m.get("data") or []:
                    ts = datetime.fromisoformat(str(d["timestamp"]).replace("Z", "+00:00")).timestamp()
                    out.append((ts, float(d["price"]), float(d["qty"]), d["side"]))
        elif venue == "binanceus":
            if m.get("e") == "trade":
                # m = True: the buyer is the maker, so the taker (aggressor) SOLD
                out.append((int(m["T"]) / 1000.0, float(m["p"]), float(m["q"]), "sell" if m["m"] else "buy"))
    except (KeyError, TypeError, ValueError):
        return []
    return [t for t in out if t[1] > 0 and t[2] > 0 and t[3] in ("buy", "sell")]


class Agg:
    def __init__(self):
        self.cur = {}

    def add(self, venue, trades, received):
        a = self.cur.setdefault(venue, {"last": None, "pv": 0.0, "v": 0.0, "buy": 0.0, "sell": 0.0, "n": 0, "lag": 0.0})
        for ts, px, sz, side in trades:
            a["last"] = px
            a["pv"] += px * sz
            a["v"] += sz
            a[side] += sz
            a["n"] += 1
            a["lag"] = max(a["lag"], received - ts)

    def flush(self, now):
        rows = [(round(now, 3), v, a["last"], a["pv"] / a["v"] if a["v"] else None, round(a["buy"], 8),
                 round(a["sell"], 8), a["n"], round(a["lag"], 3)) for v, a in self.cur.items() if a["n"]]
        self.cur = {}
        return rows


def open_db(path=None):
    db = sqlite3.connect(path or DB, timeout=2)
    try:
        db.execute("PRAGMA journal_mode=WAL")
    except sqlite3.Error:
        pass
    db.execute("CREATE TABLE IF NOT EXISTS xv_seconds(ts REAL, venue TEXT, last_px REAL, vwap REAL, buy REAL, sell REAL,"
               " n INTEGER, max_lag REAL)")
    db.execute("CREATE INDEX IF NOT EXISTS xv_seconds_ts ON xv_seconds(ts)")
    db.execute("CREATE TABLE IF NOT EXISTS xv_events(ts REAL, venue TEXT, event TEXT)")
    db.commit()
    return db


async def feed(venue, agg, events):
    import websockets
    url, sub = VENUES[venue]
    delay = 1
    while True:
        try:
            async with websockets.connect(url, ping_interval=20, max_size=2 ** 20) as ws:
                if sub:
                    await ws.send(json.dumps(sub))
                events.append((time.time(), venue, "connected"))
                delay = 1
                async for raw in ws:
                    if raw == "pong":
                        continue
                    agg.add(venue, parse(venue, json.loads(raw)), time.time())
        except Exception as exc:  # noqa: BLE001 - reconnect with capped backoff; never crash
            events.append((time.time(), venue, f"disconnected {type(exc).__name__}"[:80]))
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)


async def writer(agg, events):
    db, last_prune, pending = open_db(), 0.0, []
    while True:
        await asyncio.sleep(1.0 - (time.time() % 1.0))
        now = time.time()
        pending.extend(agg.flush(now))
        del pending[:-600]                                    # bounded if the database is unwritable
        try:
            db.executemany("INSERT INTO xv_seconds VALUES (?,?,?,?,?,?,?,?)", pending)
            db.executemany("INSERT INTO xv_events VALUES (?,?,?)", events)
            if now - last_prune > 3600:
                db.execute("DELETE FROM xv_seconds WHERE ts < ?", (now - RETENTION_DAYS * 86400,))
                db.execute("DELETE FROM xv_events WHERE ts < ?", (now - RETENTION_DAYS * 86400,))
                last_prune = now
            db.commit()
            pending.clear()
            events.clear()
        except sqlite3.Error:
            try:
                db.rollback()
            except sqlite3.Error:
                pass


async def main():
    BASE.mkdir(parents=True, exist_ok=True)
    agg, events = Agg(), []
    await asyncio.gather(writer(agg, events), *(feed(v, agg, events) for v in VENUES))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except BaseException as exc:  # noqa: BLE001 - systemd restarts us
        print(f"xvenue collector exiting: {type(exc).__name__}: {exc}", flush=True)
    os._exit(1)
