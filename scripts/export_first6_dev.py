"""FIRST 6 MIN development export for Codex (read-only, bounded, point-in-time). Research only.

Window: markets opening from --since (default 2026-11-16 02:00 UTC, the first full hour of stored stream data)
up to 2026-11-20 06:15 UTC, the v1 freeze. Every forward test (v1-v5, OF1, OF2) reserves only markets after
that, so no reserved market is exported; the report states this and counts nothing as excluded.

Per market (opens_at on a 15-minute boundary), written to markets.jsonl:
  label        FIRST 6 MIN target, independently computed from stored Coinbase one-minute candles: close of the
               candle ending at the open vs close of the candle ending at opens+6:00 (UP / DOWN / FLAT), with the
               minute-6 candle's first receipt time as label_observed_at. The official Kalshi settlement is a
               different target and is not included.
  candles      the 65 Coinbase one-minute candles ending at the open, each with its stored first_received_at
               (a candle whose first receipt is after the open is flagged received_after_open, never dropped).
  quotes       stream rows stored in the 120 s up to and including the open for Coinbase BTC/USD, Kraken BTC/USD
               and Kraken futures: the stored row timestamp (local observation/receipt), the exchange event time
               and quote receipt time exactly as stored (null when the exchange supplied none), bid/ask/sizes.
  kraken_depth Kraken spot REST rows in the same 120 s: bid/ask, top-25 depth (BTC) and imbalance; receipt time
               only (Kraken REST gives no event time).
Not available for this window (the collector started 2026-11-27): buy/sell walls, executed trades, trade
coverage. Nothing is inferred or back-filled; missing values stay null.

  python3 scripts/export_first6_dev.py --journal <8768 journal> --out-dir <new empty dir>
"""
import argparse
import gzip
import hashlib
import json
import os
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

FREEZE = datetime(2026, 11, 20, 6, 15, tzinfo=timezone.utc)     # v1 freeze: every forward test starts after this
DEFAULT_SINCE = datetime(2026, 11, 16, 2, 0, tzinfo=timezone.utc)
QUOTE_SOURCES = ("Coinbase BTC/USD stream", "Kraken BTC/USD stream", "Kraken futures stream")
DEPTH_SOURCE = "Kraken spot"
LOOKBACK_S = 120
TIME_BUDGET_S = 900


def _iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def candles_by_start(db, lo, hi):
    out = {}
    for start, payload, received in db.execute(
            "SELECT start, payload, first_received_at FROM btc_candles WHERE start>=? AND start<=? ORDER BY start",
            (lo, hi)):
        bar = json.loads(payload)
        out.setdefault(int(start), (bar, received))          # one row per start per source; keep the first source
    return out


def market(db, opens, bars):
    o = int(opens.timestamp())
    starts = range(o - 65 * 60, o, 60)
    row = {"market_id": f"KXBTC15M@{opens.isoformat()}", "opens_at": opens.isoformat(),
           "feature_cutoff": opens.isoformat(), "label": None, "candles": [], "quotes": {}, "kraken_depth": []}
    for s in starts:
        if s in bars:
            bar, received = bars[s]
            row["candles"].append({"start": s, "open": bar.get("open"), "high": bar.get("high"), "low": bar.get("low"),
                                   "close": bar.get("close"), "volume": bar.get("volume"), "first_received_at": received,
                                   "received_after_open": bool(received and received > opens.isoformat())})
    ref0, ref6 = bars.get(o - 60), bars.get(o + 300)
    if ref0 and ref6:
        a, b = float(ref0[0]["close"]), float(ref6[0]["close"])
        row["label"] = {"target": "first6", "reference_open": a, "reference_6m": b,
                        "outcome": "UP" if b > a else "DOWN" if b < a else "FLAT",
                        "label_observed_at": ref6[1], "source": "Coinbase one-minute closes (btc_candles)"}
    lo, hi = (opens - timedelta(seconds=LOOKBACK_S)).isoformat(), opens.isoformat()
    for source in QUOTE_SOURCES:
        rows = []
        for stamp, payload in db.execute("SELECT timestamp, payload FROM feed_observations WHERE source=? AND "
                                         "timestamp>? AND timestamp<=? ORDER BY timestamp", (source, lo, hi)):
            d = (json.loads(payload).get("data") or {})
            rows.append({"row_timestamp": stamp, "event_time": d.get("event_time"),
                         "quote_received_at": d.get("quote_received_at"), "bid": d.get("bid"), "ask": d.get("ask"),
                         "bid_size": d.get("bid_size"), "ask_size": d.get("ask_size"), "price": d.get("price")})
        row["quotes"][source] = rows
    for stamp, payload in db.execute("SELECT timestamp, payload FROM feed_observations WHERE source=? AND "
                                     "timestamp>? AND timestamp<=? ORDER BY timestamp", (DEPTH_SOURCE, lo, hi)):
        d = (json.loads(payload).get("data") or {})
        row["kraken_depth"].append({"row_timestamp": stamp, "observed_at": d.get("observed_at"), "bid": d.get("bid"),
                                    "ask": d.get("ask"), "depth_bid_btc": d.get("depth_bid_btc"),
                                    "depth_ask_btc": d.get("depth_ask_btc"), "depth_imbalance": d.get("depth_imbalance")})
    return row


def export(journal, out_dir, since=DEFAULT_SINCE, until=FREEZE):
    out = Path(out_dir)
    if out.exists():
        raise SystemExit("refused: output folder already exists")
    if until > FREEZE:
        raise SystemExit("refused: the window must end at or before the v1 freeze (reserved markets follow)")
    deadline = time.monotonic() + TIME_BUDGET_S
    db = sqlite3.connect(f"file:{journal}?mode=ro", uri=True, timeout=5)
    db.execute("PRAGMA query_only = 1")
    for sql, args in (("SELECT timestamp FROM feed_observations WHERE source=? AND timestamp>? AND timestamp<=?",
                       (QUOTE_SOURCES[0], "a", "b")),
                      ("SELECT start FROM btc_candles WHERE start>=? AND start<=?", (0, 1))):
        plan = [r[-1] for r in db.execute("EXPLAIN QUERY PLAN " + sql, args)]
        if any(step.startswith("SCAN") for step in plan):
            raise SystemExit(f"refused: not an indexed range search: {plan}")
    first = since + timedelta(minutes=(-since.minute) % 15, seconds=-since.second, microseconds=-since.microsecond)
    bars = candles_by_start(db, int(first.timestamp()) - 66 * 60, int(until.timestamp()) + 360)
    out.mkdir(parents=True)
    counts = {"markets": 0, "labelled": 0, "flat": 0, "missing_label": 0, "complete_candles": 0,
              "with_coinbase_quotes": 0, "with_kraken_quotes": 0, "candles_received_after_open": 0}
    path = out / "markets.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        t = first
        while t < until:
            if time.monotonic() > deadline:
                raise SystemExit("refused: export exceeded its time budget")
            row = market(db, t, bars)
            fh.write(json.dumps(row) + "\n")
            counts["markets"] += 1
            if row["label"]:
                counts["labelled"] += 1
                counts["flat"] += row["label"]["outcome"] == "FLAT"
            else:
                counts["missing_label"] += 1
            counts["complete_candles"] += len(row["candles"]) == 65
            counts["candles_received_after_open"] += sum(c["received_after_open"] for c in row["candles"])
            counts["with_coinbase_quotes"] += bool(row["quotes"][QUOTE_SOURCES[0]])
            counts["with_kraken_quotes"] += bool(row["quotes"][QUOTE_SOURCES[1]])
            t += timedelta(minutes=15)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest = {"generated_at": datetime.now(timezone.utc).isoformat(), "window": [first.isoformat(), until.isoformat()],
                "reserved_markets_excluded": 0,
                "reserved_note": "The window ends at the v1 freeze; v1-v5, OF1 and OF2 reserve only later markets.",
                "counts": counts, "files": {"markets.jsonl.gz": digest},
                "not_available": ["buy/sell walls", "executed trades", "trade coverage intervals",
                                  "official Kalshi settlement (different target)"],
                "timestamps": "All stored as recorded; nothing back-filled. row_timestamp = local observation time."}
    (out / "MANIFEST.json").write_text(json.dumps(manifest, indent=1))
    os.chmod(out, 0o700)
    return manifest


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--journal", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--since", default=DEFAULT_SINCE.isoformat())
    a = ap.parse_args(argv)
    m = export(a.journal, a.out_dir, datetime.fromisoformat(a.since))
    print(json.dumps(m["counts"]))


if __name__ == "__main__":
    main()
