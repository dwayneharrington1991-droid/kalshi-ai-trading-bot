"""Per-second executed Coinbase/Kraken flow rebuilt from the collector's raw `trades` table (read-only).

Why: `book_seconds` rows are written by a once-per-second loop that skips seconds when Oracle's CPU is starved,
but every trade is still captured by the WebSocket handlers and stored in `trades`. This exporter rebuilds the
per-second executed buy/sell volume from those raw trades, so the flow features no longer depend on the snapshot loop.

Missing-data rule (never fabricated, never forward-filled): a second [s, s+1) for a venue is emitted only when
there is POSITIVE capture evidence for it, i.e. all of
  1. it lies inside a trade-stream coverage interval: a `trade_coverage` START with no END/new START before s+1
     (a new START without an END means the previous process died, so the old interval is closed there);
  2. the same capture interval contains a LIVE `book_seconds` row at ts in [s+1, s+1+ALIVE_LOOKAHEAD_S]
     with trade_cov_s >= 1.0. A later connection cannot establish coverage of an earlier connection.
  3. a malformed trade, including a future or absent event timestamp, invalidates its receipt second.
Seconds that pass are emitted even when no trade occurred: those are genuine zero-volume seconds. Every other second
is absent from the CSV and summarised as a missing run in the manifest. Buckets use the LOCAL RECEIPT time (what a
live model can know); exchange event lag is reported separately. CVD is cumulative within one unbroken covered
segment and restarts (with a new `segment` id) after every gap.

Bounded and read-only: SQLite `mode=ro` + `query_only`; a range scan on the received_ts index (never a venue
predicate, which makes the planner scan the (venue, trade_id) key); at most MAX_SPAN_S per export. With a registry
the window must equal one registered phase exactly and that phase must have ended. Run on Oracle at low priority:
    nice -n 19 ionice -c3 python scripts/export_executed_flow.py --registry plan.json --registry-sha256 <sha> \
        --phase fit --out /path/to/new/private/dir
Outputs only `executed_flow.csv.gz` and `manifest.json` (counts, ranges, missing runs, SHA-256). No account data.
"""
import argparse
from bisect import bisect_left
from contextlib import closing
import csv
import gzip
import hashlib
import io
import json
import math
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

from research_sledgehammer_cohort import registry

DB = Path.home() / "dual-ai-alerts" / "orderbook_research.sqlite3"
VENUES = ("coinbase", "kraken")
ALIVE_LOOKAHEAD_S = 3.0          # the snapshot loop skips at most 1-2 s when overrunning
MAX_SPAN_S = 36 * 3600
LARGE_TRADE_BTC = 1.0
COLUMNS = ("ts", "venue", "segment", "buy_btc", "sell_btc", "n_buy", "n_sell", "large_buy_btc", "large_sell_btc",
           "vwap", "cvd_btc", "max_event_lag_s")
SCHEMA = "sledgehammer-executed-flow.v1"


def epoch(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def coverage_intervals(db, venue, start, end):
    """Half-open receipt-time intervals during which the venue's trade stream was subscribed, clipped to the window."""
    prior = db.execute("SELECT event FROM trade_coverage WHERE venue=? AND at<? ORDER BY at DESC LIMIT 1",
                       (venue, start)).fetchone()
    open_at = start if prior and prior[0] == "START" else None
    out = []
    for event, at in db.execute("SELECT event, at FROM trade_coverage WHERE venue=? AND at>=? AND at<? ORDER BY at",
                                (venue, start, end)):
        if open_at is not None:          # END, or a new START after a process death, both close the open interval
            if at > open_at:
                out.append((open_at, at))
            open_at = None
        if event == "START":
            open_at = at
    if open_at is not None and end > open_at:
        out.append((open_at, end))
    return out


def covered_seconds(db, venue, start, end, intervals):
    """Map each covered second to its capture interval to preserve reconnect boundaries."""
    pulses = [ts for (ts,) in db.execute(
        "SELECT ts FROM book_seconds WHERE ts>=? AND ts<? AND venue=? AND status='LIVE' "
        "AND trade_cov_s>=1 ORDER BY ts", (start + 1, end, venue)
    )]
    covered = {}
    for segment, (a, b) in enumerate(intervals):
        for sec in range(math.ceil(a), math.floor(b)):
            index = bisect_left(pulses, sec + 1)
            if index < len(pulses) and pulses[index] < b and pulses[index] <= sec + 1 + ALIVE_LOOKAHEAD_S:
                covered[sec] = segment
    return covered


def runs(missing):
    """Sorted integer seconds -> [[start, end_exclusive], ...]."""
    out = []
    for s in sorted(missing):
        if out and out[-1][1] == s:
            out[-1][1] = s + 1
        else:
            out.append([s, s + 1])
    return out


def build(db, start, end):
    secs = range(int(start), int(end))
    covered, stats = {}, {}
    invalid_seconds = {v: set() for v in VENUES}
    for v in VENUES:
        intervals = coverage_intervals(db, v, start, end)
        covered[v] = covered_seconds(db, v, start, end, intervals)
        stats[v] = {"coverage_intervals": len(intervals), "trades_read": 0, "trades_in_covered_seconds": 0,
                    "trades_in_uncovered_seconds": 0, "invalid_trades": 0}
    buckets = {}
    for venue, rts, ets, side, size, price in db.execute(
            "SELECT venue, received_ts, event_ts, side, size, price FROM trades WHERE received_ts>=? AND received_ts<?",
            (start, end)):
        if venue not in covered:
            continue
        st = stats[venue]
        st["trades_read"] += 1
        if not isinstance(rts, (int, float)) or not math.isfinite(rts):
            st["invalid_trades"] += 1
            continue
        s = math.floor(rts)
        if (side not in ("buy", "sell")
                or not all(isinstance(x, (int, float)) and math.isfinite(x) and x > 0
                           for x in (size, price, ets)) or ets > rts):
            st["invalid_trades"] += 1
            invalid_seconds[venue].add(s)
            continue
        if s not in covered[venue]:
            st["trades_in_uncovered_seconds"] += 1
            continue
        st["trades_in_covered_seconds"] += 1
        b = buckets.setdefault((venue, s), [0.0, 0.0, 0, 0, 0.0, 0.0, 0.0, 0.0])
        i = 0 if side == "buy" else 1
        b[i] += size
        b[2 + i] += 1
        if size >= LARGE_TRADE_BTC:
            b[4 + i] += size
        b[6] += price * size
        b[7] = max(b[7], rts - ets)
    rows, manifest_venues = [], {}
    for v in VENUES:
        segment, cvd, prev, prev_interval = -1, 0.0, None, None
        invalidated = invalid_seconds[v] & covered[v].keys()
        for sec in invalidated:
            del covered[v][sec]
            bucket = buckets.get((v, sec))
            if bucket is not None:
                removed = bucket[2] + bucket[3]
                stats[v]["trades_in_covered_seconds"] -= removed
                stats[v]["trades_in_uncovered_seconds"] += removed
        stats[v]["seconds_invalidated_by_trade"] = len(invalidated)
        for s in secs:
            if s not in covered[v]:
                continue
            if prev is None or s != prev + 1 or covered[v][s] != prev_interval:
                segment, cvd = segment + 1, 0.0
            prev, prev_interval = s, covered[v][s]
            buy, sell, nb, ns, lb, ls, notional, lag = buckets.get((v, s), (0.0, 0.0, 0, 0, 0.0, 0.0, 0.0, 0.0))
            cvd += buy - sell
            vol = buy + sell
            rows.append((s, v, segment, round(buy, 8), round(sell, 8), nb, ns, round(lb, 8), round(ls, 8),
                         round(notional / vol, 2) if vol else "", round(cvd, 8), round(lag, 3) if nb + ns else ""))
        missing = [s for s in secs if s not in covered[v]]
        mr = runs(missing)
        manifest_venues[v] = {**stats[v], "covered_seconds": len(covered[v]), "window_seconds": len(secs),
                              "covered_pct": round(100 * len(covered[v]) / len(secs), 3) if len(secs) else None,
                              "segments": segment + 1, "missing_runs": len(mr),
                              "longest_missing_run_s": max((b - a for a, b in mr), default=0),
                              "missing_runs_utc": [[iso(a), iso(b)] for a, b in mr[:500]],
                              "missing_runs_truncated": len(mr) > 500}
    return rows, manifest_venues


def window_from_args(a, now):
    if a.registry:
        try:
            plan = registry(Path(a.registry), a.registry_sha256)
            start, end = plan.spans[a.phase]
        except (KeyError, ValueError, TypeError, OSError) as exc:
            raise SystemExit(str(exc)) from exc
        meta = {"registry_sha256": a.registry_sha256, "phase": a.phase}
    else:
        if not (a.since and a.until):
            raise SystemExit("give --registry/--registry-sha256/--phase, or --since and --until")
        start, end = epoch(a.since), epoch(a.until)
        meta = {"registry_sha256": None, "phase": None, "unregistered_diagnostic": True}
    if not start < end or end - start > MAX_SPAN_S or start % 1 or end % 1:
        raise SystemExit("invalid or too-long window (whole seconds, at most 36 h)")
    if end > now:
        raise SystemExit("window has not ended yet; export only after the whole phase has ended")
    return start, end, meta


def export(db_path, out_dir, start, end, meta, now=None):
    out_dir = Path(out_dir)
    if out_dir.exists() and any(out_dir.iterdir()):
        raise SystemExit("output directory must be new or empty")
    out_dir.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")  # Match coverage, snapshots and trades at one SQLite read epoch.
        rows, venues = build(db, start, end)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(COLUMNS)
    w.writerows(rows)
    data = gzip.compress(buf.getvalue().encode(), compresslevel=6, mtime=0)
    (out_dir / "executed_flow.csv.gz").write_bytes(data)
    manifest = {"schema": SCHEMA, **meta, "since": iso(start), "until_exclusive": iso(end),
                "generated_at": iso(now or time.time()), "bucket_time": "local receipt (received_ts), 1 s, half-open",
                "coverage_rule": __doc__.split("Missing-data rule")[1].split("Bounded and read-only")[0].strip(),
                "exporter_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                "rows": len(rows), "columns": list(COLUMNS), "venues": venues,
                "files": {"executed_flow.csv.gz": {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}}}
    raw = (json.dumps(manifest, indent=1, sort_keys=True) + "\n").encode()
    (out_dir / "manifest.json").write_bytes(raw)
    return manifest, hashlib.sha256(raw).hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", type=Path, default=DB)
    ap.add_argument("--registry")
    ap.add_argument("--registry-sha256")
    ap.add_argument("--phase")
    ap.add_argument("--since", help="unregistered diagnostic only, e.g. 2026-12-06T00:00:00Z")
    ap.add_argument("--until")
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args()
    start, end, meta = window_from_args(a, time.time())
    manifest, digest = export(a.db, a.out, start, end, meta)
    print(json.dumps({"manifest_sha256": digest, "rows": manifest["rows"],
                      "venues": {v: {k: m[k] for k in ("covered_pct", "segments", "missing_runs", "longest_missing_run_s",
                                                       "trades_in_covered_seconds", "trades_in_uncovered_seconds")}
                                 for v, m in manifest["venues"].items()}}, indent=1))


if __name__ == "__main__":
    main()
