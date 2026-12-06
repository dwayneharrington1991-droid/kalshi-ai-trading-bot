"""Reconcile source collector rows against a bounded development export."""
import argparse
from bisect import bisect_right
import csv
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
import gzip
import hashlib
import json
import math
from pathlib import Path
import sqlite3

WINDOWS = (("prior_20s", 30, 10), ("recent_10s", 10, 0))
VENUES = ("coinbase", "kraken")
PROTECTED_CUTOFF = datetime(2026, 12, 2, 3, 30, tzinfo=timezone.utc).timestamp()
EXPORT_LOOKBACK = 1800
MAX_DECISIONS = 100
MAX_BOOK_ROWS = 100_000
MAX_TRADES = 500_000


def epoch(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.utcoffset() is None:
            raise ValueError("timestamps must include a timezone")
        number = parsed.timestamp()
    if not math.isfinite(number):
        raise ValueError("decision timestamps must be finite Unix seconds")
    return number


def verified_manifest(bundle, expected_sha):
    manifest_path = bundle / "manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise ValueError("a regular bundle manifest is required")
    raw = manifest_path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_sha:
        raise ValueError("manifest SHA-256 mismatch")
    manifest = json.loads(raw)
    lo = epoch(manifest["since"])
    hi = epoch(manifest["until_exclusive"])
    if not (lo < hi <= PROTECTED_CUTOFF):
        raise ValueError("bundle extends into the protected interval")
    files = manifest.get("files", {})
    book_path = bundle / "books.csv.gz"
    declared = files.get(book_path.name)
    if (
        not declared
        or book_path.is_symlink()
        or not book_path.is_file()
        or book_path.stat().st_size != declared["bytes"]
    ):
        raise ValueError("books export is absent or does not match the manifest")
    with book_path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != declared["sha256"]:
        raise ValueError("books export SHA-256 mismatch")
    return manifest, lo - EXPORT_LOOKBACK, hi


def load_decisions(path, export_lo, export_hi):
    decisions = []
    with path.open(newline="") as stream:
        for row in csv.DictReader(stream):
            decision = epoch(row["decision_ts"])
            if decision - 30 < export_lo or decision >= export_hi or decision > PROTECTED_CUTOFF:
                raise ValueError("decision window is outside the verified development export")
            decisions.append(
                {"decision_id": row.get("decision_id") or str(len(decisions)), "ts": decision}
            )
            if len(decisions) > MAX_DECISIONS:
                raise ValueError(f"at most {MAX_DECISIONS} decision rows are allowed")
    if not decisions:
        raise ValueError("decision CSV must contain at least one decision_ts")
    return decisions


def valid_flow_row(row):
    try:
        stamp = epoch(row["ts"])
        mid, buy, sell, coverage = (
            float(row[key]) for key in ("mid", "buy_1s", "sell_1s", "trade_cov_s")
        )
    except (KeyError, TypeError, ValueError):
        return None
    if (
        row.get("status") != "LIVE"
        or not all(math.isfinite(value) for value in (mid, buy, sell, coverage))
        or mid <= 0
        or buy < 0
        or sell < 0
        or coverage != 1
    ):
        return None
    return stamp, mid, buy, sell


def evaluate_window(rows, start, end):
    selected = sorted(
        (value for row in rows if (value := valid_flow_row(row)) and start < value[0] <= end),
        key=lambda value: value[0],
    )
    if not selected:
        return {"status": "NO_ACCEPTED_RECEIPTS", "accepted_rows": 0}
    if any(b[0] == a[0] for a, b in zip(selected, selected[1:])):
        return {"status": "DUPLICATE_RECEIPT_TIMESTAMP", "accepted_rows": len(selected)}
    if selected[0][0] - start > 1.5 or end - selected[-1][0] > 1.5:
        return {"status": "BOUNDARY_GAP", "accepted_rows": len(selected)}
    if any(b[0] - a[0] > 1.5 for a, b in zip(selected, selected[1:])):
        return {"status": "INTERNAL_GAP", "accepted_rows": len(selected)}
    volume = sum(value[2] + value[3] for value in selected)
    if volume <= 0:
        return {"status": "ZERO_EXECUTED_VOLUME", "accepted_rows": len(selected)}
    return {"status": "OBSERVED", "accepted_rows": len(selected)}


def _read_source_rows(db, venue, start, end, *, has_coverage):
    coverage = "trade_cov_s" if has_coverage else "NULL"
    return [
        dict(zip(("ts", "status", "mid", "buy_1s", "sell_1s", "trade_cov_s"), row))
        for row in db.execute(
            f"""SELECT ts,status,mid,buy_1s,sell_1s,{coverage}
                FROM book_seconds WHERE venue=? AND ts>? AND ts<=? ORDER BY ts""",
            (venue, start, end),
        )
    ]


def _read_source_trades(db, venue, start, end):
    return [
        tuple(row)
        for row in db.execute(
            """SELECT received_ts,event_ts,side,size,price FROM trades
               WHERE venue=? AND received_ts>? AND received_ts<=? ORDER BY received_ts""",
            (venue, start, end),
        )
    ]


def _trade_rollup_audit(book_rows, trades):
    valid_trades = []
    malformed = 0
    for row in trades:
        try:
            values = tuple(float(value) for value in row[:2]) + (row[2], float(row[3]), float(row[4]))
        except (TypeError, ValueError):
            malformed += 1
            continue
        if not all(math.isfinite(value) for value in values[:2] + values[3:]):
            malformed += 1
            continue
        valid_trades.append(values)
    received = [row[0] for row in valid_trades]
    checked = mismatches = 0
    for row in book_rows:
        if row.get("status") != "LIVE" or row.get("trade_cov_s") != 1:
            continue
        stamp = epoch(row["ts"])
        start = bisect_right(received, stamp - 1)
        end = bisect_right(received, stamp)
        buy = sell = 0.0
        for received_at, event_at, side, size, _price in valid_trades[start:end]:
            if stamp - 1 < event_at <= stamp:
                if side == "buy":
                    buy += size
                elif side == "sell":
                    sell += size
        checked += 1
        try:
            matches = abs(round(buy, 6) - float(row["buy_1s"])) <= 1e-6 and abs(
                round(sell, 6) - float(row["sell_1s"])
            ) <= 1e-6
        except (TypeError, ValueError):
            matches = False
        mismatches += not matches
    sides = Counter(row[2] if row[2] in ("buy", "sell") else "other" for row in valid_trades)
    invalid_chronology = sum(row[1] > row[0] for row in valid_trades)
    return {
        "trade_rows_by_side": dict(sorted(sides.items())),
        "event_after_receipt_rows": invalid_chronology,
        "malformed_trade_rows": malformed,
        "rollup_rows_checked": checked,
        "rollup_mismatches": mismatches,
    }


def _row_values_differ(source, exported):
    for field in ("status", "mid", "buy_1s", "sell_1s", "trade_cov_s"):
        left, right = source.get(field), exported.get(field)
        if field == "status":
            if left != right:
                return True
            continue
        try:
            left, right = float(left), float(right)
        except (TypeError, ValueError):
            if left not in (None, "") or right not in (None, ""):
                return True
        else:
            if not math.isclose(left, right, rel_tol=0, abs_tol=1e-8):
                return True
    return False


def _read_coverage_events(db, venue, start, end):
    prior = db.execute(
        "SELECT event,at FROM trade_coverage WHERE venue=? AND at<=? ORDER BY at DESC LIMIT 1",
        (venue, start),
    ).fetchone()
    transitions = db.execute(
        """SELECT event,at FROM trade_coverage
           WHERE venue=? AND at>? AND at<=? ORDER BY at""",
        (venue, start, end),
    ).fetchall()
    events = ([tuple(prior)] if prior is not None else []) + [tuple(row) for row in transitions]
    return events


def _coverage_state(events, start, end):
    prior = [event for event in events if event[1] <= start]
    transitions = [event for event in events if start < event[1] <= end]
    active = bool(prior and prior[-1][0] == "START")
    return {
        "known_at_window_start": bool(prior),
        "active_at_window_start": active,
        "transitions_during_window": len(transitions),
        "uninterrupted_declared_capture": active and not transitions,
    }


def _index_export_rows(bundle, windows):
    relevant = defaultdict(list)
    merged = []
    for start, end in sorted(windows):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    starts = [start for start, _ in merged]
    row_count = 0

    def in_window(stamp):
        index = bisect_right(starts, stamp) - 1
        return index >= 0 and stamp <= merged[index][1]

    with gzip.open(bundle / "books.csv.gz", "rt", newline="") as stream:
        for row in csv.DictReader(stream):
            if row.get("venue") not in VENUES:
                continue
            try:
                stamp = epoch(row["ts"])
            except (KeyError, TypeError, ValueError):
                continue
            if in_window(stamp):
                relevant[row["venue"]].append(row)
                row_count += 1
                if row_count > MAX_BOOK_ROWS:
                    raise ValueError("decision windows exceed the bounded export-row budget")
    return relevant


def diagnose(source_db, bundle, manifest_sha, decision_csv):
    manifest, export_lo, export_hi = verified_manifest(bundle, manifest_sha)
    decisions = load_decisions(decision_csv, export_lo, export_hi)
    all_windows = [
        (decision["ts"] - left, decision["ts"] - right)
        for decision in decisions
        for _, left, right in WINDOWS
    ]
    exported = _index_export_rows(bundle, all_windows)
    if source_db.is_symlink() or not source_db.is_file():
        raise ValueError("source DB must be a regular authorized offline snapshot")
    db_uri = source_db.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(db_uri, uri=True, timeout=5)) as db:
        db.execute("PRAGMA query_only=ON")
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "book_seconds" not in tables:
            raise ValueError("source database is missing book_seconds")
        columns = {row[1] for row in db.execute("PRAGMA table_info(book_seconds)")}
        required = {"ts", "venue", "status", "mid", "buy_1s", "sell_1s"}
        if required - columns:
            raise ValueError(f"source database lacks required columns: {sorted(required - columns)}")
        coverage_available = "trade_coverage" in tables
        trades_available = "trades" in tables
        has_trade_coverage_column = "trade_cov_s" in columns
        reports = []
        coverage_events = (
            {
                venue: _read_coverage_events(
                    db,
                    venue,
                    min(start for start, _ in all_windows),
                    max(end for _, end in all_windows),
                )
                for venue in VENUES
            }
            if coverage_available
            else {}
        )
        classifications = Counter()
        for decision in decisions:
            for venue in VENUES:
                decision_windows = []
                source_rows = _read_source_rows(
                    db,
                    venue,
                    decision["ts"] - 30,
                    decision["ts"],
                    has_coverage=has_trade_coverage_column,
                )
                export_rows = [
                    row for row in exported.get(venue, [])
                    if decision["ts"] - 30 < float(row["ts"]) <= decision["ts"]
                ]
                source_keys = Counter(round(float(row["ts"]), 6) for row in source_rows)
                export_keys = Counter(round(float(row["ts"]), 6) for row in export_rows)
                source_only = sum((source_keys - export_keys).values())
                export_only = sum((export_keys - source_keys).values())
                source_by_key = {
                    round(float(row["ts"]), 6): row
                    for row in source_rows
                }
                export_by_key = {
                    round(float(row["ts"]), 6): row
                    for row in export_rows
                }
                changed_rows = sum(
                    _row_values_differ(source_by_key[key], export_by_key[key])
                    for key in source_by_key.keys() & export_by_key.keys()
                )
                source_trades = (
                    _read_source_trades(db, venue, decision["ts"] - 31, decision["ts"])
                    if trades_available
                    else []
                )
                trade_audit = (
                    _trade_rollup_audit(source_rows, source_trades)
                    if trades_available
                    else {"status": "RAW_TRADES_TABLE_UNAVAILABLE"}
                )
                source_statuses = Counter(row.get("status") or "MISSING" for row in source_rows)
                source_trade_coverage = Counter(
                    "MISSING" if row.get("trade_cov_s") is None else str(row["trade_cov_s"])
                    for row in source_rows
                )
                for name, left, right in WINDOWS:
                    start, end = decision["ts"] - left, decision["ts"] - right
                    source_result = evaluate_window(source_rows, start, end)
                    export_result = evaluate_window(export_rows, start, end)
                    source_window_keys = {
                        round(float(row["ts"]), 6)
                        for row in source_rows
                        if start < float(row["ts"]) <= end
                    }
                    export_window_keys = {
                        round(float(row["ts"]), 6)
                        for row in export_rows
                        if start < float(row["ts"]) <= end
                    }
                    changed_window_rows = sum(
                        _row_values_differ(source_by_key[key], export_by_key[key])
                        for key in source_window_keys & export_window_keys
                    )
                    state = (
                        _coverage_state(coverage_events[venue], start, end)
                        if coverage_available
                        else {"status": "COVERAGE_EVENT_TABLE_UNAVAILABLE"}
                    )
                    if source_result["status"] == "OBSERVED" and export_result["status"] != "OBSERVED":
                        cause = "EXPORT_OR_ALIGNMENT_LOSS"
                    elif source_result["status"] != "OBSERVED" and export_result["status"] == "OBSERVED":
                        cause = "EXPORT_DIFFERS_FROM_SOURCE"
                    elif changed_window_rows:
                        cause = "EXPORT_VALUE_MISMATCH"
                    elif source_result["status"] == "OBSERVED":
                        cause = "FLOW_AVAILABLE"
                    elif source_result["status"] == "ZERO_EXECUTED_VOLUME":
                        cause = "LEGITIMATE_ZERO_EXECUTED_VOLUME"
                    elif not source_rows:
                        cause = "NO_SOURCE_BOOK_ROWS"
                    elif not has_trade_coverage_column:
                        cause = "SOURCE_TRADE_COVERAGE_COLUMN_UNAVAILABLE"
                    else:
                        cause = "SOURCE_COVERAGE_OR_MARKET_UNAVAILABLE"
                    classifications[cause] += 1
                    decision_windows.append(
                        {
                            "window": name,
                            "source": source_result,
                            "export": export_result,
                            "cause": cause,
                            "capture": state,
                        }
                    )
                reports.append(
                    {
                        "decision_id": decision["decision_id"],
                        "decision_ts": decision["ts"],
                        "venue": venue,
                        "source_rows": len(source_rows),
                        "export_rows": len(export_rows),
                        "source_statuses": dict(sorted(source_statuses.items())),
                        "source_trade_coverage_values": dict(sorted(source_trade_coverage.items())),
                        "source_trade_coverage_column_available": has_trade_coverage_column,
                        "source_only_rows": source_only,
                        "export_only_rows": export_only,
                        "changed_common_rows": changed_rows,
                        "raw_trade_audit": trade_audit,
                        "windows": decision_windows,
                    }
                )
    return {
        "status": "READ_ONLY_DEVELOPMENT_SOURCE_EXPORT_RECONCILIATION",
        "scope": {
            "since": manifest["since"],
            "until_exclusive": manifest["until_exclusive"],
            "manifest_sha256": manifest_sha,
        },
        "source_database": source_db.name,
        "decisions_checked": len(decisions),
        "classifications": dict(sorted(classifications.items())),
        "decisions": reports,
        "limitation": (
            "Receipt-row agreement does not prove exchange-side completeness. "
            "Trade coverage events and executable feature windows are reported separately."
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-db", required=True, type=Path, help="authorized offline collector DB snapshot")
    parser.add_argument("--bundle", required=True, type=Path, help="checksummed development export directory")
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--decisions", required=True, type=Path, help="CSV with decision_ts[,decision_id] columns")
    args = parser.parse_args()
    try:
        report = diagnose(args.source_db, args.bundle, args.manifest_sha256, args.decisions)
    except (OSError, sqlite3.Error, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
