"""Cross-market collector (research inputs only; the bot predicts Bitcoin only and never trades).

Subscribes to Coinbase Advanced Trade public `ticker` (+ `heartbeats`) for BTC, ETH, SOL, XRP, BNB, DOGE and PAXG
(tokenized gold proxy). Free, unauthenticated, real time; event time = Coinbase message timestamp, receipt time =
collector clock. Every second, writes one row per product THAT UPDATED in that second (unchanged seconds are not
written; readers apply an explicit freshness bound and never forward-fill beyond it) to its own file
~/dual-ai-alerts/crossmarket.sqlite3, plus START/END connection coverage rows, and a status JSON. Separate low-priority
service (deploy/oracle/kalshi-crossmarket.service, CPUQuota/MemoryMax bounded). RETENTION_DAYS of history.
"""
import asyncio
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.signals_display import crossmarket as xm  # noqa: E402

BASE = Path.home() / "dual-ai-alerts"
DB = BASE / "crossmarket.sqlite3"
STATUS = BASE / "crossmarket_latest.json"
URL = "wss://advanced-trade-ws.coinbase.com"
RETENTION_DAYS = 10


class State:
    def __init__(self):
        self.pending = {}            # product -> (price, bid, ask, event_ts, received_ts, updates) for this second
        self.last = {}               # product -> (price, received_ts)
        self.coverage = []           # (event, at)
        self.messages, self.rejected, self.error = 0, 0, None

    def apply(self, rows):
        for product, price, bid, ask, event, received in rows:
            n = self.pending.get(product, (None,) * 5 + (0,))[5]
            self.pending[product] = (price, bid, ask, event, received, n + 1)
            self.last[product] = (price, received)


def open_db(path=DB):
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE IF NOT EXISTS cross_seconds(ts INTEGER, product TEXT, price REAL, bid REAL, ask REAL, "
               "event_ts REAL, received_ts REAL, updates INTEGER, PRIMARY KEY(product, ts)) WITHOUT ROWID")
    db.execute("CREATE TABLE IF NOT EXISTS cross_coverage(event TEXT, at REAL)")
    db.commit()
    return db


def flush(db, st, second):
    # Label each row by the second its last update was RECEIVED (not the flush second), so ts never precedes
    # receipt; received_ts stays the authoritative cutoff field for readers.
    rows = [(int(v[4]), p, *v) for p, v in st.pending.items()]
    st.pending = {}
    if rows:
        db.executemany("INSERT OR REPLACE INTO cross_seconds VALUES(?,?,?,?,?,?,?,?)", rows)
    if st.coverage:
        db.executemany("INSERT INTO cross_coverage VALUES(?,?)", st.coverage)
        st.coverage = []
    db.commit()
    return len(rows)


async def feed(st):
    import websockets
    delay = 1
    while True:
        try:
            async with websockets.connect(URL, ping_interval=20, max_size=2 ** 22) as ws:
                for ch in ("heartbeats", "ticker"):
                    await ws.send(json.dumps({"type": "subscribe", "product_ids": list(xm.PRODUCTS), "channel": ch}))
                st.coverage.append(("START", time.time())); st.error = None; delay = 1
                async for raw in ws:
                    received = time.time()
                    st.messages += 1
                    m = json.loads(raw)
                    if m.get("channel") == "ticker":
                        rows = xm.parse_ticker(m, received)
                        st.rejected += 0 if rows else 1
                        st.apply(rows)
        except Exception as exc:  # noqa: BLE001 - reconnect on any failure, recorded
            st.error = f"{type(exc).__name__}: {exc}"[:160]
        st.coverage.append(("END", time.time()))
        await asyncio.sleep(delay); delay = min(delay * 2, 60)


def write_status_safely(status: dict, attempts: int = 5) -> bool:
    """Replace the status file atomically. A transient Windows sharing lock (readers holding the file)
    must not kill the collector: retry briefly, then skip this status write and keep collecting."""
    tmp = STATUS.with_suffix(".tmp")
    for i in range(attempts):
        try:
            tmp.write_text(json.dumps(status))
            os.replace(tmp, STATUS)
            return True
        except PermissionError:
            time.sleep(0.05 * (2 ** i))
        except OSError:
            break
    return False


async def writer(st):
    db, last_prune = open_db(), 0.0
    while True:
        await asyncio.sleep(1.0 - (time.time() % 1.0))
        now = time.time()
        flush(db, st, int(now) - 1)
        status = {"generated_at": now, "messages": st.messages, "rejected": st.rejected, "last_error": st.error,
                  "products": {p: {"price": v[0], "age_s": round(now - v[1], 3)} for p, v in st.last.items()}}
        write_status_safely(status)
        if now - last_prune > 3600:
            for p in xm.PRODUCTS:                          # per product: uses the (product, ts) key, no scan
                db.execute("DELETE FROM cross_seconds WHERE product=? AND ts < ?", (p, now - RETENTION_DAYS * 86400))
            db.commit(); last_prune = now


async def main():
    st = State()
    await asyncio.gather(feed(st), writer(st))


if __name__ == "__main__":
    asyncio.run(main())
