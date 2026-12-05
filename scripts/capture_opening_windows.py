"""Private capture of the 180 s of raw Coinbase BTC-USD executions before each opening (research only).

The collector keeps raw trades for 7 days only. This preserves, per READY opening, every Coinbase trade received in
[opens - 182 s, opens) with its immutable trade ID, exchange event time and collector receipt time, plus the
trade-channel START/END coverage events inside the window, so an opening-sequence study
(docs/opening-sequence-research.md) can be fed later. Labels are NOT written here: they are joined from the official
outcomes at export time, after settlement. Rows are appended (gzip members, one per day file) and never rewritten.

Output stays private on the server: ~/dual-ai-alerts/private/opening_windows/YYYYMMDD.jsonl.gz
"""
import gzip
import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

HOME = Path.home() / "dual-ai-alerts"
OUT = HOME / "private" / "opening_windows"
WINDOW_S = 180
WARMUP_S = 2  # the first grid timestamp may use a receipt up to two seconds earlier
LOOKBACK_S = 1800
SCHEMA = "opening-window-capture-v2"
_MID = re.compile(r"\"market_id\": \"([A-Za-z0-9_.-]+)\"")


def captured(out_dir=OUT, now=None):
    """Market ids already written. With `now`, only the day files a 30-minute lookback can touch (today, yesterday):
    re-reading every day file each run grew without bound (2026-12-05 CPU audit)."""
    done = set()
    files = sorted(out_dir.glob("*.jsonl.gz")) if out_dir.exists() else []
    if now is not None:
        keep = {f"{now - timedelta(days=k):%Y%m%d}.jsonl.gz" for k in (0, 1)}
        files = [p for p in files if p.name in keep]
    for p in files:
        with gzip.open(p, "rt") as fh:
            for line in fh:
                if not line.strip():
                    continue
                m = _MID.search(line, 0, 400)         # rows start {"schema": ..., "market_id": ...}: skip the ticks
                done.add(m.group(1) if m else json.loads(line)["market_id"])
    return done


def window_row(flow, ticker, opens, closes, now):
    o = datetime.fromisoformat(opens).timestamp()
    ticks = [{"event_id": tid, "price": price, "event_at": raw, "event_ts": ets,
              "received_at": datetime.fromtimestamp(rts, timezone.utc).isoformat(), "side": side, "size": size}
             for tid, raw, ets, rts, side, size, price in flow.execute(
                 "SELECT trade_id, event_at_raw, event_ts, received_ts, side, size, price FROM trades "
                 "WHERE +venue='coinbase' AND received_ts>=? AND received_ts<? ORDER BY received_ts, trade_id",  # +venue: use trades_received (the PK-on-venue plan scanned every coinbase trade; runs overlapped)
                 (o - WINDOW_S - WARMUP_S, o))]
    cov = [{"event": e, "at": datetime.fromtimestamp(t, timezone.utc).isoformat()}
           for e, t in flow.execute("SELECT event, at FROM trade_coverage WHERE venue='coinbase' AND at<=? ORDER BY at", (o,))]
    last_start = max((c for c in cov if c["event"] == "START"), key=lambda c: c["at"], default=None)
    ended_after = [c for c in cov if c["event"] == "END" and last_start and c["at"] > last_start["at"]]
    covered = bool(last_start) and not ended_after and \
        datetime.fromisoformat(last_start["at"]).timestamp() <= o - WINDOW_S - WARMUP_S
    flags = [] if covered else ["TRADE_CHANNEL_NOT_CONTINUOUSLY_COVERED"]
    if not ticks:
        flags.append("NO_TRADES_IN_WINDOW")
    return {"schema": SCHEMA, "market_id": ticker, "opens_at": opens, "closes_at": closes, "target": "opening_final",
            "window_s": WINDOW_S, "warmup_s": WARMUP_S, "captured_at": now.isoformat(),
            "coinbase_spot": {"venue": "coinbase", "product": "BTC-USD", "ticks": ticks},
            "coverage_events_up_to_open": cov[-10:], "missing_flags": flags,
            "provenance": "orderbook_research.sqlite3 trades (receipt-time window, immutable trade_id); "
                          "event_at is the exchange timestamp as received; label joined after settlement"}


def run(alerts, flowdb, now=None, out_dir=OUT):
    now = now or datetime.now(timezone.utc)
    # sent.sqlite3 is a rollback-journal DB written by the live alert service: read the openings and CLOSE before the
    # slow trade queries (an open cursor held a SHARED lock -> "database is locked" in the alert service, 2026-12-05)
    a = sqlite3.connect(f"file:{alerts}?mode=ro", uri=True, timeout=5)
    try:
        openings = a.execute(
            "SELECT ticker, opens_at, closes_at FROM openings WHERE kind='READY' AND opens_at>=? AND opens_at<=?",
            ((now - timedelta(seconds=LOOKBACK_S)).isoformat(), (now - timedelta(seconds=5)).isoformat())).fetchall()
    finally:
        a.close()
    f = sqlite3.connect(f"file:{flowdb}?mode=ro", uri=True, timeout=5)
    done = captured(out_dir, now)
    rows = [window_row(f, t, o, c, now) for t, o, c in openings if t not in done]
    if rows:
        out_dir.mkdir(parents=True, exist_ok=True)
        with gzip.open(out_dir / f"{now:%Y%m%d}.jsonl.gz", "at") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")
    return len(rows)


if __name__ == "__main__":
    print(json.dumps({"captured": run(HOME / "sent.sqlite3", HOME / "orderbook_research.sqlite3")}))
