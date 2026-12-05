"""Live BTC order books + trade flow collector (read-only public market data; signals-only bot, never trades).

Runs as its own low-priority service (deploy/oracle/kalshi-orderbook.service, CPUQuota/MemoryMax bounded), so the
8768 server is not loaded. Keeps Coinbase BTC-USD level2 and Kraken BTC/USD depth-25 books in memory
(src/signals_display/orderbook_live.py), plus executed trades, and every second:
  * writes ~/dual-ai-alerts/orderbook_latest.json (the dashboard reads it through /api/orderbook);
  * appends one compact row per venue to ~/dual-ai-alerts/orderbook_research.sqlite3 (its own file, never the
    journal), keeping RETENTION_DAYS of history.
Reconnects with capped exponential backoff. A checksum mismatch, sequence gap or crossed book marks the venue
RESYNC and reconnects; nothing stale is ever labelled LIVE.
"""
import asyncio
import json
import os
import sqlite3
import struct
import sys
import threading
import time
from datetime import datetime
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.signals_display import orderbook_live as ob  # noqa: E402

import websockets  # noqa: E402

BASE = Path.home() / "dual-ai-alerts"
OUT = BASE / "orderbook_latest.json"
DB = BASE / "orderbook_research.sqlite3"
# Engine C: 10-level book snapshots once per second per venue, in their OWN file (never blocks the main research
# db), bounded retention. Each row: mid + 40 float32 = per level i (bid bps below mid, bid BTC, ask bps above mid,
# ask BTC). ~35 MB/day for both venues.
LEVELS_DB = BASE / "orderbook_levels.sqlite3"
LEVELS_N, LEVELS_RETENTION_DAYS, LEVELS_MAX_PENDING = 10, 14, 120
RETENTION_DAYS = 14
KRAKEN = "wss://ws.kraken.com/v2"
COINBASE = "wss://advanced-trade-ws.coinbase.com"


def ts(v):
    try:
        value = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return value.timestamp() if value.utcoffset() is not None else None
    except (TypeError, ValueError):
        return None


def record_trade(flow, event_at, side, size, price, trade_id, received_at, log=None):
    event = ts(event_at)
    if event is None or event > received_at or trade_id is None:
        return False
    ok = flow.add(event, side, float(size), float(price), str(trade_id))
    if ok and log is not None:          # raw trade, original exchange timestamp string kept verbatim
        log.append((str(trade_id), str(event_at), event, received_at, side, float(size), float(price)))
    return ok


class State:
    def __init__(self):
        self.books = {"coinbase": ob.Book("Coinbase BTC-USD"), "kraken": ob.Book("Kraken BTC/USD", depth=ob.KRAKEN_DEPTH)}
        self.flows = {"coinbase": ob.TradeFlow(), "kraken": ob.TradeFlow()}
        self.trade_log = {"coinbase": [], "kraken": []}
        self.prev_walls = {"coinbase": None, "kraken": None}
        self.messages = {"coinbase": 0, "kraken": 0}
        self.errors = {"coinbase": None, "kraken": None}


async def kraken(st):
    book, flow, delay = st.books["kraken"], st.flows["kraken"], 1
    while True:
        try:
            async with websockets.connect(KRAKEN, ping_interval=20, max_size=2 ** 22) as ws:
                book.reset("CONNECTING")
                for ch in ({"channel": "book", "symbol": ["BTC/USD"], "depth": ob.KRAKEN_DEPTH},
                           {"channel": "trade", "symbol": ["BTC/USD"]}):
                    await ws.send(json.dumps({"method": "subscribe", "params": ch}))
                async for raw in ws:
                    m = json.loads(raw, parse_float=Decimal)
                    st.messages["kraken"] += 1
                    ch, typ = m.get("channel"), m.get("type")
                    if ch == "book":
                        for d in m.get("data") or []:
                            if typ == "snapshot":
                                book.reset("CONNECTING")
                            for side, key in (("bid", "bids"), ("ask", "asks")):
                                for lv in d.get(key) or []:
                                    book.apply(side, Decimal(lv["price"]), Decimal(lv["qty"]))
                            book.truncate()
                            if ob.kraken_checksum(book) != int(d.get("checksum", -1)):
                                book.reset("RESYNC"); st.errors["kraken"] = "checksum mismatch"
                                raise ConnectionError("kraken checksum mismatch")
                            book.status = "OK"
                            book.last_event = ts(d.get("timestamp")) or time.time()
                            book.last_receipt = time.time()
                    elif ch == "trade" and typ == "snapshot":
                        flow.start_coverage(time.time())     # subscription live: every later trade is captured
                    elif ch == "trade" and typ == "update":
                        received_at = time.time()
                        flow.start_coverage(received_at)
                        for t in m.get("data") or []:
                            record_trade(flow, t.get("timestamp"), t.get("side"), t["qty"], t["price"],
                                         t.get("trade_id"), received_at, st.trade_log["kraken"])
            delay = 1
        except Exception as exc:                    # reconnect with capped backoff; never crash the service
            st.errors["kraken"] = f"{type(exc).__name__}: {exc}"[:160]
            flow.end_coverage()
            book.status = "DISCONNECTED" if book.status != "RESYNC" else "RESYNC"
            await asyncio.sleep(delay); delay = min(delay * 2, 60)


async def coinbase(st):
    book, flow, delay = st.books["coinbase"], st.flows["coinbase"], 1
    while True:
        seq = ob.SequenceTracker()
        try:
            async with websockets.connect(COINBASE, ping_interval=20, max_size=2 ** 24) as ws:
                book.reset("CONNECTING")
                for ch in ("heartbeats", "level2", "market_trades"):
                    await ws.send(json.dumps({"type": "subscribe", "product_ids": ["BTC-USD"], "channel": ch}))
                async for raw in ws:
                    m = json.loads(raw)
                    st.messages["coinbase"] += 1
                    if "sequence_num" in m and not seq.ok(int(m["sequence_num"])):
                        book.reset("RESYNC"); st.errors["coinbase"] = "sequence gap"
                        raise ConnectionError("coinbase sequence gap")
                    ch = m.get("channel")
                    if ch == "l2_data":
                        for ev in m.get("events") or []:
                            if ev.get("type") == "snapshot":
                                book.reset("CONNECTING")
                            for u in ev.get("updates") or []:
                                book.apply("bid" if u.get("side") == "bid" else "ask",
                                           Decimal(u["price_level"]), Decimal(u["new_quantity"]))
                        book.status = "OK"
                        book.last_event = ts(m.get("timestamp")) or time.time()
                        book.last_receipt = time.time()
                    elif ch == "market_trades":
                        received_at = time.time()
                        for ev in m.get("events") or []:
                            if ev.get("type") == "snapshot":
                                flow.start_coverage(received_at)   # subscription live: every later trade is captured
                            if ev.get("type") != "update":
                                continue
                            flow.start_coverage(received_at)
                            for t in ev.get("trades") or []:
                                aggressor = {"BUY": "sell", "SELL": "buy"}.get(t.get("side"))
                                record_trade(flow, t.get("time"), aggressor, t["size"], t["price"],
                                             t.get("trade_id"), received_at, st.trade_log["coinbase"])
            delay = 1
        except Exception as exc:
            st.errors["coinbase"] = f"{type(exc).__name__}: {exc}"[:160]
            flow.end_coverage()
            book.status = "DISCONNECTED" if book.status != "RESYNC" else "RESYNC"
            await asyncio.sleep(delay); delay = min(delay * 2, 60)


BASE_COLUMNS = ("ts", "venue", "status", "mid", "spread", "bid_025", "ask_025", "imb_010", "imb_025", "buy_1s",
                "sell_1s", "cvd", "top_bid_wall", "top_bid_wall_px", "top_ask_wall", "top_ask_wall_px", "event_age")
# trade_cov_s: seconds of the last 1 s with complete trade capture (1.0 = complete), so research can require full
# coverage for any window; large_*_1s: BTC in single trades >= LARGE_TRADE_BTC during that second.
NEW_COLUMNS = ("trade_cov_s", "large_buy_1s", "large_sell_1s")
INSERT_SQL = (f"INSERT INTO book_seconds ({','.join(BASE_COLUMNS + NEW_COLUMNS)}) "
              f"VALUES ({','.join('?' * (len(BASE_COLUMNS) + len(NEW_COLUMNS)))})")


def large_1s(flow, now):
    buy = sell = 0.0
    for t, side, size, _ in reversed(flow.trades):
        if t <= now - 1:
            break
        if t <= now and size >= ob.LARGE_TRADE_BTC:
            if side == "buy":
                buy += size
            else:
                sell += size
    return round(buy, 6), round(sell, 6)


TRADE_RETENTION_DAYS = 7      # ~100 MB/day for both venues; coverage intervals are tiny and kept


DB_TIMEOUT_S = 30.0           # wait this long for a lock before giving up on this second's write
PENDING_MAX = 1200            # unwritten book rows kept while the database is unavailable (~10 min, 2 venues)
TRADES_PENDING_MAX = 200000   # unwritten trades kept (bounded; never invented, oldest dropped first)
WRITE_FAIL_EXIT_S = 120.0     # writes failing this long -> exit so systemd restarts a clean process
# 2026-12-01 23:20Z - 2026-12-02 02:36Z: the process stayed "active" for 3 h 16 min but wrote NO rows for either venue
# (no exception, so nothing restarted it) -> 17 of 19 later research decisions had no covered receipts. A separate
# thread now exits the process when the writer loop stops ticking, even if the event loop itself is blocked.
LOOP_STALL_EXIT_S = 120.0
_heartbeat = [time.time()]


def loop_watchdog(beat=_heartbeat, limit=LOOP_STALL_EXIT_S, clock=time.time, sleep=time.sleep, exit_=os._exit, once=False):
    """Exit (systemd restarts a clean process) when the writer heartbeat is older than limit seconds."""
    while True:
        sleep(10.0)
        if clock() - beat[0] > limit:
            print(f"{datetime.now().isoformat(timespec='seconds')} writer loop stalled {clock() - beat[0]:.0f} s; "
                  "exiting for a clean restart", flush=True)
            exit_(4)
            return
        if once:
            return


def take_trades(st, pending):
    """Move captured trades and coverage events into the pending buffers (cleared only after a commit)."""
    for key in ("coinbase", "kraken"):
        log, st.trade_log[key] = st.trade_log[key], []
        pending["trades"].extend((key, *t) for t in log)
        events, st.flows[key].coverage_events = st.flows[key].coverage_events, []
        pending["coverage"].extend((key, e, at) for e, at in events)
    for name, cap in (("trades", TRADES_PENDING_MAX), ("coverage", TRADES_PENDING_MAX), ("rows", PENDING_MAX)):
        if len(pending[name]) > cap:
            pending["dropped"][name] = pending["dropped"].get(name, 0) + len(pending[name]) - cap
            del pending[name][:len(pending[name]) - cap]


def levels_row(now, venue, view, n=LEVELS_N):
    """Compact n-level snapshot from the depth_view ladders (already computed; no extra book sorting)."""
    mid, bids, asks = view.get("mid"), view.get("bids") or [], view.get("asks") or []
    if view.get("status") != "LIVE" or not mid or len(bids) < n or len(asks) < n:
        return None
    vals = []
    for (bp, bq, _), (ap, aq, _) in zip(bids[:n], asks[:n]):
        vals += [(mid - bp) / mid * 1e4, bq, (ap - mid) / mid * 1e4, aq]
    return (now, venue, mid, n, struct.pack(f"<{4 * n}f", *vals))


def unpack_levels(n, blob):
    v = struct.unpack(f"<{4 * n}f", blob)
    return [v[4 * i:4 * i + 4] for i in range(n)]


def levels_db(path=None):
    db = sqlite3.connect(path or LEVELS_DB, timeout=1)
    try:
        db.execute("PRAGMA journal_mode=WAL")
    except sqlite3.Error:
        pass
    db.execute("CREATE TABLE IF NOT EXISTS book_levels(ts REAL, venue TEXT, mid REAL, n INTEGER, data BLOB)")
    db.execute("CREATE INDEX IF NOT EXISTS book_levels_ts ON book_levels(ts)")
    db.commit()
    return db


def persist_levels(db, rows, now, state):
    """Best effort and isolated: a failure never affects the main research rows; pending is capped."""
    del rows[:-LEVELS_MAX_PENDING]
    try:
        if rows:
            db.executemany("INSERT INTO book_levels VALUES (?,?,?,?,?)", rows)
        if now - state.get("pruned", 0.0) > 3600:
            db.execute("DELETE FROM book_levels WHERE ts < ?", (now - LEVELS_RETENTION_DAYS * 86400,))
            state["pruned"] = now
        db.commit()
        rows.clear()
        return True
    except sqlite3.Error:
        try:
            db.rollback()
        except sqlite3.Error:
            pass
        return False


def persist(db, pending):
    """Write all pending rows in ONE transaction. Never raises on a database error: rolls back (so no transaction
    is ever left open holding locks) and keeps the rows for the next second. True if committed."""
    try:
        if pending["rows"]:
            db.executemany(INSERT_SQL, pending["rows"])
        if pending["trades"]:
            db.executemany("INSERT OR IGNORE INTO trades VALUES (?,?,?,?,?,?,?,?)", pending["trades"])
        if pending["coverage"]:
            db.executemany("INSERT INTO trade_coverage VALUES (?,?,?)", pending["coverage"])
        db.commit()
    except sqlite3.Error as exc:
        try:
            db.rollback()
        except sqlite3.Error:
            pass
        pending["last_error"] = f"{type(exc).__name__}: {exc}"[:200]
        return False
    pending["rows"].clear()
    pending["trades"].clear()
    pending["coverage"].clear()
    pending["last_error"] = None
    return True


def flush_trades(db, st):
    """Drain captured trades/coverage and write them now (kept for callers and tests; the writer uses persist())."""
    p = {"rows": [], "trades": [], "coverage": [], "dropped": {}, "last_error": None}
    take_trades(st, p)
    if not persist(db, p):
        raise sqlite3.OperationalError(p["last_error"])


def research_db(path=None):
    db = sqlite3.connect(path or DB, timeout=DB_TIMEOUT_S)
    # WAL: research readers never block this writer and this writer never blocks them (2026-12-02 lock incidents).
    try:
        mode = db.execute("PRAGMA journal_mode=WAL").fetchone()[0]
    except sqlite3.Error:
        mode = "unchanged (locked at start; retried on the next start)"
    print(f"{datetime.now().isoformat(timespec='seconds')} research db journal_mode={mode}", flush=True)
    db.execute("""CREATE TABLE IF NOT EXISTS book_seconds(ts REAL, venue TEXT, status TEXT, mid REAL, spread REAL,
        bid_025 REAL, ask_025 REAL, imb_010 REAL, imb_025 REAL, buy_1s REAL, sell_1s REAL, cvd REAL,
        top_bid_wall REAL, top_bid_wall_px REAL, top_ask_wall REAL, top_ask_wall_px REAL, event_age REAL)""")
    db.execute("CREATE INDEX IF NOT EXISTS book_seconds_ts ON book_seconds(ts)")
    # Raw executed trades (bounded retention) and explicit trade-capture intervals, for point-in-time research.
    db.execute("""CREATE TABLE IF NOT EXISTS trades(venue TEXT, trade_id TEXT, event_at_raw TEXT, event_ts REAL,
        received_ts REAL, side TEXT, size REAL, price REAL, PRIMARY KEY(venue, trade_id))""")
    db.execute("CREATE INDEX IF NOT EXISTS trades_received ON trades(received_ts)")
    db.execute("CREATE TABLE IF NOT EXISTS trade_coverage(venue TEXT, event TEXT, at REAL)")
    have = {row[1] for row in db.execute("PRAGMA table_info(book_seconds)")}
    for col in NEW_COLUMNS:                      # additive only; existing rows keep NULL, readers name their columns
        if col not in have:
            db.execute(f"ALTER TABLE book_seconds ADD COLUMN {col} REAL")
    db.commit()
    return db


async def writer(st):
    db, last_prune = research_db(), 0.0
    try:
        ldb = levels_db()
    except sqlite3.Error:
        ldb = None
    lrows, lstate = [], {}
    pending = {"rows": [], "trades": [], "coverage": [], "dropped": {}, "last_error": None}
    last_ok = time.time()
    while True:
        await asyncio.sleep(1.0 - (time.time() % 1.0))
        now = time.time()
        _heartbeat[0] = now
        out, rows = {"generated_at": now, "venues": {}}, []
        for key in ("coinbase", "kraken"):
            view, walls = ob.depth_view(st.books[key], now, st.prev_walls[key], st.flows[key])
            st.prev_walls[key] = walls if view.get("status") == "LIVE" else None
            win = st.flows[key].windows(now)
            view.update(trades=win, cvd_btc=round(st.flows[key].cvd, 6), pressure=ob.pressure(view, win),
                        messages=st.messages[key], last_error=st.errors[key])
            out["venues"][key] = view
            lr = levels_row(now, key, view)
            if lr:
                lrows.append(lr)
            if view.get("mid"):
                bw = max((w for w in view["walls"] if w["side"] == "bid"), key=lambda w: w["size_btc"], default=None)
                aw = max((w for w in view["walls"] if w["side"] == "ask"), key=lambda w: w["size_btc"], default=None)
                b = view["bands"]
                rows.append((now, key, view["status"], view["mid"], view["spread"], b["0.25%"]["bid_btc"], b["0.25%"]["ask_btc"],
                             b["0.10%"]["imbalance"], b["0.25%"]["imbalance"], win["1s"]["buy_btc"], win["1s"]["sell_btc"],
                             view["cvd_btc"], bw and bw["size_btc"], bw and bw["price"], aw and aw["size_btc"], aw and aw["price"],
                             view["age_s"], win["1s"]["covered_s"], *large_1s(st.flows[key], now)))
        tmp = OUT.with_suffix(".tmp")
        tmp.write_text(json.dumps(out, default=float))
        os.replace(tmp, OUT)
        pending["rows"].extend(rows)
        take_trades(st, pending)
        if persist(db, pending):
            last_ok = now
        if ldb is not None:
            persist_levels(ldb, lrows, now, lstate)
        else:
            print(f"{datetime.now().isoformat(timespec='seconds')} research db write deferred: {pending['last_error']} "
                  f"(pending {len(pending['rows'])} rows)", flush=True)
            if now - last_ok > WRITE_FAIL_EXIT_S:
                print("research db unwritable for too long; exiting for a clean restart", flush=True)
                os._exit(3)
        if now - last_prune > 3600 and not pending["rows"]:
            try:
                db.execute("DELETE FROM book_seconds WHERE ts < ?", (now - RETENTION_DAYS * 86400,))   # own file only
                db.execute("DELETE FROM trades WHERE received_ts < ?", (now - TRADE_RETENTION_DAYS * 86400,))
                db.commit()
                last_prune = now
            except sqlite3.Error:
                try:
                    db.rollback()
                except sqlite3.Error:
                    pass


async def main():
    st = State()
    _heartbeat[0] = time.time()
    threading.Thread(target=loop_watchdog, name="writer-watchdog", daemon=True).start()
    await asyncio.gather(kraken(st), coinbase(st), writer(st))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except BaseException as exc:  # noqa: BLE001 - never linger half-alive holding the database; systemd restarts us
        print(f"collector exiting: {type(exc).__name__}: {exc}", flush=True)
    os._exit(1)
