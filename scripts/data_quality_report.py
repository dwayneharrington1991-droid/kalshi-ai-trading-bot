"""Read-only per-venue data-quality report for the public Coinbase/Kraken collector (Engines B/C/I inputs).

Reports, per venue and window: per-second row coverage, LIVE share, gaps (> 3 s, > 30 s, longest), one-second trade
coverage (covered_s > 0), WebSocket reconnects (trade_coverage START events) and the
age of the newest row. Missing seconds are reported as missing - never filled. Opens SQLite read-only with a short busy
timeout so it cannot block the collector's writer. Usage (Oracle, low priority):
    nice -n 19 python scripts/data_quality_report.py [--hours 6] [--db ~/dual-ai-alerts/orderbook_research.sqlite3]
"""
import argparse
import json
import sqlite3
import time
from pathlib import Path

DB = Path.home() / "dual-ai-alerts" / "orderbook_research.sqlite3"
VENUES = ("coinbase", "kraken")


def venue_report(db, venue, start, end):
    n = live = covered = gaps3 = gaps30 = 0
    longest, prev, last = 0.0, start, None
    for ts, status, cov in db.execute("SELECT ts, status, trade_cov_s FROM book_seconds WHERE venue=? AND ts>=? AND ts<? "
                                      "ORDER BY ts", (venue, start, end)):
        n += 1
        live += status == "LIVE"
        covered += isinstance(cov, (int, float)) and cov > 0
        d = ts - prev
        gaps3 += d > 3
        gaps30 += d > 30
        longest = max(longest, d)
        prev = last = ts
    longest = max(longest, end - prev)
    span = end - start
    # (a per-venue trades COUNT needs one table-row read per trade - millions of random reads on Oracle; the per-second
    # trade_cov_s above already measures executed-trade capture)
    reconnects = db.execute("SELECT COUNT(*) FROM trade_coverage WHERE venue=? AND event='START' AND at>=? AND at<?",
                            (venue, start, end)).fetchone()[0]
    return {"rows": n, "row_coverage_pct": round(100 * n / span, 2), "live_pct": round(100 * live / n, 2) if n else None,
            "trade_covered_seconds_pct": round(100 * covered / span, 2), "gaps_over_3s": gaps3, "gaps_over_30s": gaps30,
            "longest_gap_s": round(longest, 1),
            "ws_reconnects": reconnects, "newest_row_age_s": round(end - last, 1) if last else None}


def report(db_path=DB, hours=24.0, now=None):
    end = now or time.time()
    start = end - hours * 3600
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2)
    db.execute("PRAGMA busy_timeout=2000")
    cols = {r[1] for r in db.execute("PRAGMA table_info(book_seconds)")}
    if "trade_cov_s" not in cols:
        raise SystemExit("book_seconds has no trade_cov_s column")
    return {"generated_at": end, "hours": hours, "venues": {v: venue_report(db, v, start, end) for v in VENUES}}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--hours", type=float, default=6.0)   # cold 24 h reads are slow while the disk is busy
    ap.add_argument("--db", type=Path, default=DB)
    a = ap.parse_args()
    print(json.dumps(report(a.db, a.hours), indent=1))


if __name__ == "__main__":
    main()
