"""Capture public Kalshi order books once per second over the final 130 s of the current KXBTC15M market (research
benchmark for LAST 2 MIN FLIP; read-only GET, no credentials, no orders). Appends to the private
~/dual-ai-alerts/private/flip/last2_quotes.sqlite3 with receipt times. Run from cron ~2:15 before each close."""
import json
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paper_trader import fetch_quote  # noqa: E402  (public GET + parser; no order code)

HOME = Path.home() / "dual-ai-alerts"
OUT = HOME / "private" / "flip" / "last2_quotes.sqlite3"
WINDOW_S = 130


def open_db(path=OUT):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE IF NOT EXISTS last2_quotes(ticker TEXT, closes_ts REAL, received_ts REAL, tau REAL, "
               "yes_bid REAL, yes_bid_size REAL, no_bid REAL, no_bid_size REAL, error TEXT)")
    return db


def current_market(alerts, now):
    a = sqlite3.connect(f"file:{alerts}?mode=ro", uri=True, timeout=5)
    r = a.execute("SELECT ticker, closes_at FROM openings WHERE kind='READY' AND opens_at<=? ORDER BY opens_at DESC LIMIT 1",
                  (datetime.fromtimestamp(now, timezone.utc).isoformat(),)).fetchone()
    a.close()
    return (r[0], datetime.fromisoformat(r[1]).timestamp()) if r else (None, None)


def run(alerts=HOME / "sent.sqlite3", db_path=OUT):
    ticker, close = current_market(alerts, time.time())
    if not ticker or not 0 < close - time.time() <= WINDOW_S + 60:
        return 0
    db, n = open_db(db_path), 0
    while time.time() < close - WINDOW_S:
        time.sleep(0.2)
    while time.time() <= close + 2:
        t0 = time.time()
        try:
            q = fetch_quote(ticker, 1.0)
            row = (ticker, close, q.received_ts, close - q.received_ts, q.yes_bid, q.yes_bid_size, q.no_bid, q.no_bid_size, None)
        except Exception as exc:  # noqa: BLE001 - recorded, never filled in
            row = (ticker, close, time.time(), close - time.time(), None, None, None, None, f"{type(exc).__name__}"[:60])
        db.execute("INSERT INTO last2_quotes VALUES(?,?,?,?,?,?,?,?,?)", row); db.commit(); n += 1
        time.sleep(max(0.0, 1.0 - (time.time() - t0)))
    return n


if __name__ == "__main__":
    print(json.dumps({"captured": run()}))
