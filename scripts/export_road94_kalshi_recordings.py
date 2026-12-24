"""Export a PR #46 packet from sealed, pinned Kalshi WebSocket recordings."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from decimal import Decimal
import gzip
from hashlib import file_digest
from io import TextIOWrapper
import json
from pathlib import Path
import re
import sqlite3
import tempfile

from export_sledgehammer_development import iso
from research_engine_c_streamed import preflight
from research_master_coordination import guard_cohort
from research_road90_book import Book
from research_road90_official_settlement import iso_epoch
from research_road90_phase2_master_runner import _json_bytes, _num, _pinned
from research_road90_reversal_events import NEW_RECORDING_START
from research_road94_kalshi_intake import DIGEST, MAX_QUOTES, audit
from research_road94_flip_live_tape import quote_row
from research_scalp_execution_audit import MAX_AGE
from research_sledgehammer_cohort import registry, span, utc_now

COLS = ("t", "event_t", "receipt_t", "quote_age", "ub", "ua", "ubs", "uas", "db", "da", "dbs", "das")
MAX_LINE = 1024 * 1024
MAX_MARKET_QUOTES = 100_000
MAX_SOURCE_ROWS = 12_000_000
RESETS = {"gap_invalidated", "connected", "connecting", "reconnect", "session_end"}
BOOK_MESSAGES = {"orderbook_snapshot", "orderbook_delta"}
RAW_FILE = re.compile(r"ws_[0-9]+(?:\.[0-9]+)?\.jsonl\.gz\Z")
# Published 90301 FLIP study. Its historical registration does not authorize
# retrofit to the older PR #46 rules, including the before-fit registry freeze.
FLIP_90301 = ("2026-12-17T18:00:00Z", "2026-12-21T06:30:00Z")


def checked_phase(plan, phase, now):
    guard_cohort(plan)
    old_lo, old_hi = span(FLIP_90301)
    if any(a < old_hi and old_lo < b for a, b in plan.spans.values()):
        raise ValueError("90301 FLIP study is reserved for its original protocol")
    lo, hi = plan.spans[phase]
    if (lo < NEW_RECORDING_START or now < hi or plan.frozen >= plan.spans["fit"][0]
            or (phase != "prospective" and now >= plan.spans["prospective"][0])):
        raise ValueError("requires a matured phase and a genuine before-fit registration")
    return lo, hi


def source_index(root, data, plantag, phase, window):
    if (data.get("schema") != "road94-recording-source/1" or data.get("registry_sha256") != plantag
            or data.get("phase") != phase or not 0 < len(data["files"]) <= 256):
        raise ValueError("recording inventory is not bound to this phase")
    files = []
    previous = window[0]
    names = set()
    for source in data["files"]:
        name = source["file"]
        start, end = span((source["first_eligible"], source["end_exclusive"]))
        if (not RAW_FILE.fullmatch(name) or name in names or not previous <= start < end <= window[1]
                or not DIGEST.fullmatch(source["sha256"]) or type(source["bytes"]) is not int
                or not 0 < source["bytes"] <= 512 * 1024 * 1024):
            raise ValueError("overlapping, unsealed, invalid or out-of-phase recording file")
        path = root / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size != source["bytes"]:
            raise ValueError("recording path or size mismatch")
        files.append((path, source["sha256"], start, end))
        names.add(name)
        previous = end
    return files


def raw_records(path, expected):
    with path.open("rb") as raw:
        if file_digest(raw, "sha256").hexdigest() != expected:
            raise ValueError(f"recording digest mismatch: {path.name}")
        raw.seek(0)
        with gzip.GzipFile(fileobj=raw) as stream:
            while line := stream.readline(MAX_LINE + 1):
                if len(line) > MAX_LINE or not line.endswith(b"\n"):
                    raise ValueError("oversized or incomplete recording row")
                if line.strip():
                    yield json.loads(line)
        raw.seek(0)
        if file_digest(raw, "sha256").hexdigest() != expected:
            raise ValueError("recording changed during export")


def market_index(evidence, window, fee_dir):
    result = {}
    opens = set()
    verified = set()
    for ticker, record in evidence["markets"].items():
        metadata = record["market_metadata"]
        opening, close = (iso_epoch(metadata[k]) for k in ("open_time", "close_time"))
        fees = record["fees"]
        sha = fees["schedule_sha256"]
        if (ticker != metadata["ticker"] or not ticker.startswith("KXBTC15M-") or opening in opens
                or not window[0] <= opening < close <= window[1] or opening % 900 or close - opening != 900
                or fees.get("ticker") != ticker or not DIGEST.fullmatch(sha)
                or not _num(fees.get("multiplier")) or not 0 <= fees["multiplier"] <= 10
                or not _num(fees.get("effective_from")) or not _num(fees.get("effective_until"))
                or not fees["effective_from"] <= opening < close <= fees["effective_until"]):
            raise ValueError("invalid registered market boundary or fee evidence")
        if sha not in verified:
            _pinned(fee_dir / sha, sha, 5_000_000)
            verified.add(sha)
        result[ticker] = opening, close, fees["multiplier"]
        opens.add(opening)
    if not result:
        raise ValueError("no official market evidence for phase")
    return result


def source_event(msg):
    values = []
    if "ts_ms" in msg:
        if type(msg["ts_ms"]) is not int or not 0 < msg["ts_ms"] < 10**15:
            raise ValueError("invalid exchange timestamp in milliseconds")
        values.append(msg["ts_ms"] / 1000)
    if "ts" in msg:
        values.append(iso_epoch(msg["ts"]))
    if values and max(values) - min(values) > .001 + 1e-8:
        raise ValueError("conflicting exchange timestamp fields")
    return values[0] if values else None


def apply_update(book, kind, msg, received):
    def level(price, size, *, delta=False):
        p, n = Decimal(str(price)), Decimal(str(size))
        if (not p.is_finite() or not n.is_finite() or not 0 < p < 1 or p != round(p, 4)
                or abs(n) > 10**12 or (not delta and n < 0)):
            raise ValueError("invalid orderbook price or depth")
        return p

    if kind == "orderbook_snapshot":
        for field in ("yes_dollars_fp", "no_dollars_fp"):
            levels = msg.get(field, [])
            if not isinstance(levels, list) or len(levels) > 9999 or len({level(p, s) for p, s in levels}) != len(levels):
                raise ValueError("duplicate or oversized book snapshot")
        book.apply_snapshot(msg, received)
    else:
        if msg["side"] not in ("yes", "no"):
            raise ValueError("unknown orderbook side")
        p = level(msg["price_dollars"], msg["delta_fp"], delta=True)
        levels = book.yes if msg["side"] == "yes" else book.no
        if levels.get(float(p), Decimal(0)) + Decimal(str(msg["delta_fp"])) < 0:
            book.invalidate()
            return
        book.apply_delta(msg, received)


def replay(files, markets, db):
    books, last_quote, last_book, seq = {}, {}, {}, {}
    block_until = {}
    counts = Counter()
    previous_end = None

    def invalidate():
        for ticker in books:
            if ticker in last_quote:
                block_until[ticker] = last_quote[ticker] + MAX_AGE
        books.clear()
        seq.clear()

    for path, digest, start, end in files:
        if previous_end != start:
            invalidate()
        previous_end = end
        for rec in raw_records(path, digest):
            counts["source_records"] += 1
            if counts["source_records"] > MAX_SOURCE_ROWS:
                raise ValueError("source row budget exceeded")
            at, kind = rec["received_at"], rec["type"]
            if not _num(at) or not start <= at < end:
                raise ValueError("actual receipt falls outside its authorized source interval")
            if kind in RESETS:
                invalidate()
                continue
            sid, n = rec.get("sid"), rec.get("seq")
            sequence_ok = type(sid) is int and type(n) is int and rec.get("seq_status") == "ok"
            if type(sid) is int and type(n) is int:
                if not sequence_ok or (sid in seq and n != seq[sid] + 1):
                    invalidate()
                    sequence_ok = False
                    counts["sequence_breaks"] += 1
                if len(seq) >= 256 and sid not in seq:
                    raise ValueError("too many sequence streams")
                seq[sid] = n
            if kind not in BOOK_MESSAGES:
                continue
            msg = rec["msg"]
            ticker = msg["market_ticker"]
            if ticker not in markets:
                continue
            opening, close, _ = markets[ticker]
            if not opening <= at < close:
                counts["outside_market"] += 1
                continue
            for old in list(books):
                if markets[old][1] <= at:
                    del books[old]
            if at <= last_book.get(ticker, -1):
                raise ValueError("duplicate or regressing local orderbook receipt")
            last_book[ticker] = at
            if not sequence_ok:
                invalidate()
                continue
            book = books.setdefault(ticker, Book(ticker))
            event = source_event(msg)
            if event is not None and not opening <= event <= at:
                counts["outside_or_future_exchange_clock"] += 1
                book.invalidate()
                if ticker in last_quote:
                    block_until[ticker] = last_quote[ticker] + MAX_AGE
                continue
            apply_update(book, kind, msg, at)
            row = quote_row(book, opening, at)
            if row is None:
                if ticker in last_quote:
                    block_until[ticker] = last_quote[ticker] + MAX_AGE
                continue
            if event is None:
                counts["book_updates_without_exchange_clock"] += 1
                continue
            if at <= block_until.get(ticker, -1):
                counts["resync_gap_rows_omitted"] += 1
                continue
            # Use the exact observation clock on both columns. Quote age is
            # zero at receipt, while exchange-to-local latency stays explicit.
            t = at - opening
            row.update(t=t, receipt_t=t, event_t=event-opening, quote_age=0.)
            db.execute("INSERT INTO quotes VALUES (?, ?, ?)", (ticker, t, json.dumps([row[k] for k in COLS], allow_nan=False)))
            last_quote[ticker] = at
            counts["quote_rows"] += 1
            if counts["quote_rows"] > MAX_QUOTES:
                raise ValueError("packet quote budget exceeded; choose a new smaller registered phase")
    return dict(counts)


def phase_archive(path, db, markets):
    with path.open("wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", compresslevel=1, mtime=0) as compressed, \
            TextIOWrapper(compressed, encoding="utf-8", newline="\n") as archive:
        for ticker, (opening, close, multiplier) in sorted(markets.items(), key=lambda pair: pair[1][0]):
            count, = db.execute("SELECT COUNT(*) FROM quotes WHERE ticker=?", (ticker,)).fetchone()
            if not 0 < count <= MAX_MARKET_QUOTES:
                raise ValueError(f"market {ticker} lacks eligible two-clock quotes or exceeds the per-market limit")
            header = {"opens_at": iso(opening), "closes_at": iso(close), "ticker": ticker, "outcome": None,
                      "fee_multiplier": multiplier, "cols": COLS}
            archive.write(json.dumps(header, separators=(",", ":"))[:-1] + ',"rows":[')
            for i, (row,) in enumerate(db.execute("SELECT row FROM quotes WHERE ticker=? ORDER BY t", (ticker,))):
                archive.write(("," if i else "") + row)
            archive.write("]}\n")


def file_sha(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def export(args, now):
    plan = registry(args.registry, args.registry_sha256)
    window = checked_phase(plan, args.phase, now)
    source = json.loads(_pinned(args.sources, args.sources_sha256, 256_000))
    quotes_input = source_index(args.recordings, source, plan.digest, args.phase, window)
    evidence = json.loads(_pinned(args.official_evidence, args.official_evidence_sha256, 32 * 1024 * 1024))
    if (evidence.get("schema") != "road94-official-input/1" or evidence.get("registry_sha256") != plan.digest
            or evidence.get("phase") != args.phase):
        raise ValueError("official evidence belongs to another phase")
    markets = market_index(evidence, window, args.fee_schedules)
    if args.out.exists():
        raise FileExistsError(args.out)

    with tempfile.TemporaryDirectory(dir=args.out.parent, prefix=".road94-packet-") as temporary:
        stage = Path(temporary)
        quotes = stage / "kalshi.jsonl.gz"
        with closing(sqlite3.connect(stage / "quotes.sqlite")) as db:
            db.execute("CREATE TABLE quotes (ticker TEXT, t REAL, row TEXT, PRIMARY KEY(ticker,t))")
            counts = replay(quotes_input, markets, db)
            if not counts.get("quote_rows"):
                raise ValueError(f"phase lacks eligible two-clock quotes: {counts}")
            phase_archive(quotes, db, markets)
        manifest = stage / "manifest.json"
        manifest.write_bytes(_json_bytes({"since": iso(window[0]), "until_exclusive": iso(window[1]),
            "market_count": len(markets), "kalshi_quote_rows": counts["quote_rows"], "quote_clock": "actual_local_receipt",
            "phase": args.phase, "registry_sha256": plan.digest, "sources_sha256": args.sources_sha256,
            "official_input_sha256": args.official_evidence_sha256, "replay_counts": counts,
            "files": {quotes.name: {"bytes": quotes.stat().st_size, "sha256": file_sha(quotes)}}}))
        manifest_sha = file_sha(manifest)
        sidecar = stage / "evidence.json"
        sidecar.write_bytes(_json_bytes({"schema": "road94-kalshi-evidence/1", "registry_sha256": plan.digest,
            "phase": args.phase, "quote_manifest_sha256": manifest_sha, "markets": evidence["markets"]}))
        evidence_sha = file_sha(sidecar)
        report = audit(argparse.Namespace(registry=args.registry, registry_sha256=plan.digest, phase=args.phase,
            quotes=stage, quotes_sha256=manifest_sha, evidence=sidecar, evidence_sha256=evidence_sha), now)
        # Exclusive destination; publish the manifest last as a completion marker.
        args.out.mkdir(mode=0o700)
        for item in (quotes, sidecar, manifest):
            item.rename(args.out / item.name)
    return {**report, "quotes": str(args.out.resolve()), "quotes_sha256": manifest_sha,
            "evidence": str((args.out / sidecar.name).resolve()), "evidence_sha256": evidence_sha}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("fit", "calibration", "prospective"), required=True)
    for name in ("registry", "sources", "official-evidence", "recordings", "fee-schedules", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
        if name in ("registry", "sources", "official-evidence"):
            parser.add_argument("--" + name + "-sha256", required=True)
    args = parser.parse_args()
    preflight()
    print(json.dumps(export(args, utc_now()), sort_keys=True))


if __name__ == "__main__":
    main()
