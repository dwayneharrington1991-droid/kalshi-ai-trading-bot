"""Read-only bounded Oracle export for pre-XEX Sledgehammer development."""
import argparse
from contextlib import closing, contextmanager
import csv
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import json
import math
import re
import shutil
import sqlite3
from pathlib import Path
from time import monotonic, sleep

import research_scalp as sc

START = "2026-12-01T00:00:00+00:00"
CUTOFF = "2026-12-02T03:30:00+00:00"
LOOKBACK = 1800
MARKET = re.compile(r"KXBTC15M-[A-Z0-9-]{5,40}\Z")
VENUES = ("coinbase", "kraken")
PRODUCTS = ("BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD", "DOGE-USD", "BNB-USD", "XAU-USD")
XVENUES = ("okx", "bitstamp", "binanceus")
BOOK_FIELDS = ("ts", "venue", "status", "mid", "spread", "bid_025", "ask_025", "imb_010", "imb_025",
               "buy_1s", "sell_1s", "cvd", "top_bid_wall", "top_ask_wall", "event_age",
               "trade_cov_s", "large_buy_1s", "large_sell_1s")
TRADE_FIELDS = ("received_ts", "event_ts", "venue", "side", "size", "price")
CROSS_FIELDS = ("received_ts", "ts", "product", "price", "bid", "ask", "event_ts", "updates")
XV_FIELDS = ("ts", "venue", "last_px", "vwap", "buy", "sell", "n", "max_lag")
LEDGER_KINDS = ("SHADOW_TGT_SIGNAL", "SHADOW_TGT_EXIT")
REASONS = ("TARGET REACHED", "WINDOW ENDED")
QUERY_SECONDS = 1.5
PAGE_ROWS = 256
MAX_LEDGER_PAGES = 80
MAX_TRADE_ROWS = 500_000
MASTER_READ_BYTES = 8 * 1024 * 1024
MASTER_LINE_BYTES = 8192


def epoch(s):
    t = datetime.fromisoformat(s)
    if t.utcoffset() is None:
        raise ValueError("timestamps must include timezone offsets")
    return t.timestamp()


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


@contextmanager
def reader(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.25)) as db:
        db.execute("PRAGMA query_only=ON")
        if db.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
            raise ValueError(f"{path.name}: requires WAL on a live source; export from a separately authorized snapshot")
        yield db


def rows(db, sql, args, *, require_search=True, range_column=None):
    deadline = monotonic() + QUERY_SECONDS
    db.set_progress_handler(lambda: int(monotonic() > deadline), 1000)
    try:
        plan = [r[-1] for r in db.execute("EXPLAIN QUERY PLAN " + sql, args)]
        if require_search and not any(
            "SEARCH " in detail and
            (range_column is None or (range_column + ">?" in detail and range_column + "<?" in detail))
            for detail in plan
        ):
            raise ValueError("required SQLite range index is unavailable")
        return db.execute(sql, args).fetchall()
    finally:
        db.set_progress_handler(None, 0)


def json_line(f, value):
    f.write(json.dumps(value, allow_nan=False, separators=(",", ":")) + "\n")


def quote_paths(path, dest, lo, hi, *, source_reader=reader, fail_on_catalog_limit=False):
    catalog_sql = ("SELECT ticker,closes_at FROM btc_engine_contracts "
                   "WHERE closes_at>? AND closes_at<=? AND mode=? ORDER BY closes_at LIMIT 120")
    valid = {}
    output_quotes = 0
    with source_reader(path) as db, gzip.open(dest, "xt", compresslevel=1) as out:
        catalog = rows(db, catalog_sql, (iso(lo), iso(hi), sc.MODE))
        if fail_on_catalog_limit and len(catalog) == 120:
            raise ValueError("quote export reached its catalog budget")
        for ticker, closed in catalog:
            if not MARKET.fullmatch(ticker or ""):
                continue
            end = epoch(closed)
            opened = end - 900
            if not (lo <= opened < end <= hi and opened % 900 == 0):
                continue
            if any(x[0] == opened for x in valid.values()):
                raise ValueError("multiple public markets have the same quarter-hour opening")
            opening = iso(opened)
            # Strict right boundary, including when the close equals the protection cutoff.
            params = (sc.MODE, ticker, opening, iso(end - 0.000001))
            sql = sc.path_sql(sc.FEATURES) + " LIMIT 2700"
            records = rows(db, sql, params)
            if len(records) == 2700:
                raise ValueError("a market exceeds the quote-row budget")
            points, fee, fee_values = [], None, set()
            previous = -math.inf
            for stamp, prob, book_ts, ref, ref_ts, strike, fm, *values in records:
                collected = epoch(stamp)
                if not opened <= collected < end or collected - previous < 1:
                    continue
                book_age = collected - epoch(book_ts) if book_ts else None
                ref_age = collected - epoch(ref_ts) if ref_ts else None
                if sc.num(fm, 0, 10) is not None:
                    fee_values.add(fm)
                quotes = [sc.num(v, 0, 1 if i % 4 < 2 else math.inf) for i, v in enumerate(values[:8])]
                points.append([collected-opened, sc.num(prob, 0, 1), book_age, sc.num(ref, 0), ref_age,
                               sc.num(strike, 0), *quotes, *(sc.num(v) for v in values[8:])])
                previous = collected
            if len(fee_values) == 1:
                fee = fee_values.pop()
            valid[ticker] = (opened, end)
            output_quotes += len(points)
            json_line(out, {"ticker": ticker, "opens_at": opening, "closes_at": iso(end), "outcome": None,
                            "fee_multiplier": fee, "cols": sc.COLS, "rows": points})
            sleep(.015)
    return valid, output_quotes


def csv_feed(source, dest, table, columns, key, category, allowed, lo, hi):
    count = 0
    with reader(source) as db, gzip.open(dest, "xt", compresslevel=1, newline="") as f:
        writer = csv.writer(f)
        writer.writerow(columns)
        optional = {"trade_cov_s", "large_buy_1s", "large_sell_1s"}
        available = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
        fields = ",".join(f"NULL AS {c}" if c in optional and c not in available else c for c in columns)
        step = 60 if table == "trades" else 900
        for left in range(int(lo), int(hi), step):
            end = min(left + step, hi)
            # The first category column of the cross-market primary key must be bound.
            if table == "cross_seconds":
                selected = []
                for kind in allowed:
                    selected.extend(rows(db, f"SELECT {fields} FROM {table} "
                                         f"WHERE {category}=? AND {key}>=? AND {key}<? AND received_ts<?",
                                         (kind, left, end, hi)))
                writer.writerows(sorted(selected))
                count += len(selected)
            else:
                placeholders = ",".join("?" for _ in allowed)
                sql = (f"SELECT {fields} FROM {table} WHERE {key}>=? AND {key}<? "
                       f"AND {category} IN ({placeholders}) ORDER BY {key} LIMIT 12000")
                selected = rows(db, sql, (left, end, *allowed))
                if len(selected) >= 12000:
                    raise ValueError(f"{table}: row budget exceeded")
                if table == "trades":
                    if count + len(selected) > MAX_TRADE_ROWS:
                        raise ValueError("public raw trade budget exceeded; choose a shorter development interval")
                    selected = [(a, b, c, side if side in ("buy", "sell") else None, size, price)
                                for a, b, c, side, size, price in selected]
                if table == "book_seconds":
                    selected = [(*row[:2], row[2] if row[2] in ("LIVE", "STALE", "DISCONNECTED") else None, *row[3:])
                                for row in selected]
                writer.writerows(selected)
                count += len(selected)
            sleep(.015)
    return count


def paper_events(source, dest, eligible):
    """No real account, manual-fill, alert-delivery, position or unfiltered JSON export."""
    count, last_id = 0, 0
    with reader(source) as db, gzip.open(dest, "xt", compresslevel=1) as out:
        for _ in range(MAX_LEDGER_PAGES):
            keys = rows(db, "SELECT id FROM events WHERE id>? ORDER BY id LIMIT ?", (last_id, PAGE_ROWS))
            if not keys:
                return {"rows": count, "scan_complete": True}
            end_id = keys[-1][0]
            # Specified JSON fields only, selected after the event is matched to a development market.
            data = rows(db, "SELECT id,ts,kind,ticker,side,qty,price,fee,net FROM events "
                        "WHERE id>? AND id<=? AND book='TARGET_SCALP_SHADOW' AND kind IN (?,?)",
                        (last_id, end_id, *LEDGER_KINDS))
            selected = []
            for record in data:
                window = eligible.get(record[3])
                if window is not None and window[0] <= record[1] < window[1] and record[4] in ("UP", "DOWN"):
                    selected.append((record, window))
            if selected:
                placeholders = ",".join("?" for _ in selected)
                details = rows(
                    db, "SELECT id,json_extract(detail,'$.target'),json_extract(detail,'$.signal_id'),"
                    "json_extract(detail,'$.reason'),json_extract(detail,'$.exit_by') FROM events "
                    f"WHERE id IN ({placeholders})",
                    tuple(record[0] for record, _ in selected),
                )
                by_id = {eid: (target, signal_id, reason, exit_by)
                         for eid, target, signal_id, reason, exit_by in details}
            else:
                by_id = {}
            for record, window in selected:
                eid, ts, kind, ticker, side, qty, price, fee, net = record
                target, signal_id, reason, exit_by = by_id[eid]
                json_line(out, {"id": eid, "ts": ts, "ticker": ticker, "kind": kind, "side": side,
                                "qty": sc.num(qty, 0), "price": sc.num(price, 0, 1), "fee": sc.num(fee, 0),
                                "net": sc.num(net), "target": sc.num(target, 0, 1),
                                "signal_id": signal_id if type(signal_id) is int else None,
                                "reason": reason if reason in REASONS else None,
                                "exit_by": sc.num(exit_by, *window)})
                count += 1
            last_id = end_id
            sleep(.015)
    return {"rows": count, "scan_complete": False}


def master_rows(source, dest, eligible):
    count, read_bytes = 0, 0
    if not eligible:
        return {"rows": 0, "scan_complete": False}
    min_open = min(x[0] for x in eligible.values())
    max_close = max(x[1] for x in eligible.values())
    with source.open("rb") as reader_, gzip.open(dest, "xt", compresslevel=1) as out:
        while read_bytes < MASTER_READ_BYTES:
            line = reader_.readline(MASTER_LINE_BYTES)
            if not line:
                return {"rows": count, "scan_complete": True}
            read_bytes += len(line)
            if not line.endswith(b"\n"):
                return {"rows": count, "scan_complete": False}
            head = re.match(rb'\{"ts":([0-9]+(?:\.[0-9]+)?),', line)
            if head is None or not min_open <= float(head[1]) < max_close:
                continue  # Never deserialize a row with a protected timestamp.
            item = json.loads(line)
            ts = item["ts"]
            ticker = item.get("ticker")
            if ticker not in eligible:
                continue
            opened, closed = eligible[ticker]
            if not opened <= ts < closed:
                continue
            sides = {}
            for side in ("UP", "DOWN"):
                src = item.get("sides", {}).get(side, {})
                fields = {k: sc.num(src.get(k)) for k in ("bid", "ask", "kalshi_mid", "mom_cents", "flow60")}
                fields["scores"] = {k: sc.num(src.get("scores", {}).get(k), 0, 1)
                                    for k in ("tox", "chart2", "mom", "flow")}
                sides[side] = fields
            json_line(out, {"ts": ts, "ticker": ticker, "t": ts-opened, "secs_left": closed-ts,
                            "quote_fresh": item.get("quote_fresh") is True, "sides": sides})
            count += 1
    return {"rows": count, "scan_complete": False}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--journal", required=True, type=Path, help="confirmed 8768 prediction journal")
    ap.add_argument("--home", type=Path, default=Path.home() / "dual-ai-alerts")
    ap.add_argument("--out", required=True, type=Path, help="must be a new directory")
    ap.add_argument("--since", default=START)
    ap.add_argument("--until", default=CUTOFF)
    args = ap.parse_args()
    lo, hi = epoch(args.since), epoch(args.until)
    if not epoch(START) <= lo < hi <= epoch(CUTOFF) or lo % 900 or hi % 900:
        ap.error("use quarter-hour UTC boundaries within the pre-protection development interval")
    if shutil.disk_usage(args.out.absolute().parent).free < 512 * 1024 * 1024:
        ap.error("less than 512 MiB available for this bounded export")
    args.out.mkdir(mode=0o700)
    home = args.home
    eligible, n_quotes = quote_paths(args.journal, args.out / "kalshi.jsonl.gz", lo, hi)
    report = {"since": iso(lo), "until_exclusive": iso(hi), "market_count": len(eligible),
              "kalshi_quote_rows": n_quotes, "section_status": {}}
    for name, path, table, fields, key, category, allowed in (
        ("books", home / "orderbook_research.sqlite3", "book_seconds", BOOK_FIELDS, "ts", "venue", VENUES),
        ("trades", home / "orderbook_research.sqlite3", "trades", TRADE_FIELDS, "received_ts", "venue", VENUES),
        ("cross", home / "crossmarket.sqlite3", "cross_seconds", CROSS_FIELDS, "ts", "product", PRODUCTS),
        ("xvenue", home / "xvenue" / "xvenue.sqlite3", "xv_seconds", XV_FIELDS, "ts", "venue", XVENUES),
    ):
        if path.is_file():
            temp = args.out / f"{name}.csv.partial"
            try:
                count = csv_feed(path, temp, table, fields, key, category, allowed, lo - LOOKBACK, hi)
            except (sqlite3.Error, ValueError):
                report["section_status"][name] = {"status": "refused_or_incomplete", "scan_complete": False}
            else:
                temp.rename(args.out / f"{name}.csv.gz")
                report["section_status"][name] = {"rows": count, "scan_complete": True}
        else:
            report["section_status"][name] = {"status": "source_unavailable"}
    for name, path, export in (
        ("paper", home / "scalp" / "scalp.sqlite3", paper_events),
        ("master", home / "scalp" / "master_shadow.jsonl", master_rows),
    ):
        if path.is_file():
            try:
                report["section_status"][name] = export(path, args.out / f"{name}.jsonl.gz", eligible)
            except (OSError, sqlite3.Error, ValueError):
                report["section_status"][name] = {"status": "refused_or_incomplete", "scan_complete": False}
        else:
            report["section_status"][name] = {"status": "source_unavailable"}
    report["files"] = {}
    for path in sorted(args.out.glob("*.gz")):
        if report["section_status"].get(path.name.split(".")[0], {}).get("status") == "refused_or_incomplete":
            continue
        with path.open("rb") as f:
            report["files"][path.name] = {"bytes": path.stat().st_size, "sha256": hashlib.file_digest(f, "sha256").hexdigest()}
    with (args.out / "manifest.json").open("x") as f:
        json_line(f, report)
    print(json.dumps(report, separators=(",", ":")))


if __name__ == "__main__":
    main()
