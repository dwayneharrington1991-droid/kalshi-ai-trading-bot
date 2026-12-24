"""Score prospective shadow contract-price forecasts against the Kalshi book that actually followed them (90281).

For each shadow forecast (decision_t, horizon_s, market_ticker, median path of 1-second YES prices):
  - expired: the decision time is at or after the market close encoded in the ticker. Rejected, never scored.
  - abstained / unparseable: counted, never scored.
  - unresolved: the recordings do not contain a valid book at decision_t or at decision_t + horizon_s.
  - scored: predicted YES price at the horizon (median[horizon_s/step_s - 1]) versus the realized YES mid at the horizon,
    with a persistence baseline (the YES mid at decision_t). Outcome labels come only from later recorded book states.

Research-only. Writes a summary and per-forecast rows outside the repository. Nothing here trains or tunes a model.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import research_road90_book as BK  # noqa: E402

RECORD_DIR = Path(os.path.expanduser("~/.kalshi-research/recordings"))
SHADOW_DIR = Path(os.path.expanduser("~/.kalshi-research/shadow"))
OUT_DIR = Path(os.path.expanduser("~/.kalshi-research/shadow_scores"))

_MONTHS = {m: i for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}


def market_close_epoch(ticker):
    """Close time from a KXBTC15M ticker (Eastern wall clock). None when unreadable: fail closed."""
    import re
    from datetime import datetime
    from zoneinfo import ZoneInfo
    m = re.match(r"^KXBTC15M-26([A-Z]{3})(\d{2})(\d{2})(\d{2})-", ticker or "")
    if not m or m.group(1) not in _MONTHS:
        return None
    try:
        dt = datetime(2026, _MONTHS[m.group(1)], int(m.group(2)), int(m.group(3)), int(m.group(4)),
                      tzinfo=ZoneInfo("America/New_York"))
    except ValueError:
        return None
    return dt.timestamp()


def load_shadow(shadow_dir: Path = SHADOW_DIR):
    rows = []
    for f in sorted(glob.glob(str(shadow_dir / "shadow_*.jsonl"))):
        with open(f, encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                o = r.get("output")
                if not isinstance(o, dict) or o.get("kind") != "CONTRACT_PRICE_FORECAST":
                    continue
                rows.append({"engine": r.get("engine"), "file": os.path.basename(f), **o})
    return rows


def mid_of(top):
    return (top["bid"] + top["ask"]) / 2.0 if top else None


def score(forecasts, books_at):
    """books_at(ticker, t) -> top-of-book dict or None, as of time t. Returns per-forecast result dicts."""
    out = []
    for f in forecasts:
        base = {"engine": f["engine"], "market_ticker": f.get("market_ticker"), "decision_t": f.get("decision_t"),
                "horizon_s": f.get("horizon_s"), "file": f["file"]}
        close = market_close_epoch(f.get("market_ticker"))
        t0, h = f.get("decision_t"), f.get("horizon_s")
        if f.get("abstain"):
            out.append({**base, "status": "abstained", "reason": f.get("abstain_reason")}); continue
        if close is None or t0 is None or h is None:
            out.append({**base, "status": "rejected", "reason": "unreadable_ticker_or_time"}); continue
        if t0 >= close:
            out.append({**base, "status": "rejected", "reason": "expired_market"}); continue
        med = f.get("median") or []
        step = f.get("step_s") or 1.0
        idx = int(round(h / step)) - 1
        if idx < 0 or idx >= len(med):
            out.append({**base, "status": "rejected", "reason": "horizon_outside_forecast"}); continue
        t1 = t0 + h
        top0 = books_at(f["market_ticker"], t0)
        top1 = books_at(f["market_ticker"], t1) if t1 < close else None
        m0, m1 = mid_of(top0), mid_of(top1)
        if m0 is None or m1 is None:
            out.append({**base, "status": "unresolved", "reason": "no_valid_book_at_decision_or_horizon"}); continue
        pred = float(med[idx])
        out.append({**base, "status": "scored", "pred": pred, "persist": m0, "realized": m1,
                    "abs_err": abs(pred - m1), "abs_err_persist": abs(m0 - m1),
                    "moved_up_pred": pred > m0, "moved_up_realized": m1 > m0})
    return out


def summarize(results):
    summary = {}
    for r in results:
        key = (r["engine"], r["horizon_s"])
        s = summary.setdefault(str(key), {"status": {}, "scored": 0, "mae_pred": 0.0, "mae_persist": 0.0,
                                         "direction_hits": 0})
        s["status"][r["status"]] = s["status"].get(r["status"], 0) + 1
        if r["status"] == "scored":
            s["scored"] += 1
            s["mae_pred"] += r["abs_err"]
            s["mae_persist"] += r["abs_err_persist"]
            s["direction_hits"] += int(r["moved_up_pred"] == r["moved_up_realized"])
    for s in summary.values():
        n = s["scored"]
        s["mae_pred"] = round(s["mae_pred"] / n, 5) if n else None
        s["mae_persist"] = round(s["mae_persist"] / n, 5) if n else None
        s["direction_accuracy"] = round(s["direction_hits"] / n, 4) if n else None
    return summary


def select_recordings(paths, forecasts, lead_s: float = 7200.0):
    """Recordings that can hold any queried state: files starting at or after (earliest decision time - lead),
    so no full-archive replay is needed. Each file name carries its start epoch (ws_<epoch>.jsonl[.gz][.partial])."""
    import re
    times = [f["decision_t"] for f in forecasts if f.get("decision_t") is not None and not f.get("abstain")]
    if not times:
        return []
    floor = min(times) - lead_s
    keep = []
    for p in paths:
        m = re.search(r"ws_(\d+)(?:\.\d+)?\.jsonl", os.path.basename(p))
        if m and float(m.group(1)) >= floor:
            keep.append(p)
    return sorted(keep)


def stream_records(path: Path, chunk: int = 1 << 20):
    """Yield records one at a time with bounded memory (90286): read and decompress in 1 MiB chunks; a truncated
    final gzip member or partial last line is dropped, never guessed."""
    import zlib
    dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
    carry = ""
    with open(path, "rb") as fh:
        while True:
            raw = fh.read(chunk)
            if not raw:
                break
            try:
                text = dec.decompress(raw).decode("utf-8", "replace")
            except zlib.error:
                break
            parts = (carry + text).split("\n")
            carry = parts.pop()
            for line in parts:
                if line.strip():
                    try:
                        yield json.loads(line)
                    except json.JSONDecodeError:
                        continue


def books_lookup(recordings, queries):
    """One time-ordered pass. queries: dict ticker -> list of times. Each query is answered with the top-of-book
    state as of its time, i.e. before any record received after that time is applied. Queries after the last record
    stay unanswered (unresolved), never guessed."""
    import heapq
    heap = []
    for tk, times in queries.items():
        for t in set(times):
            heapq.heappush(heap, (t, tk))
    answers = {}
    last_top = {}
    books = {}
    for path in recordings:
        for rec in stream_records(Path(path)):
            rtype = rec.get("type")
            received = float(rec.get("received_at", 0.0))
            while heap and heap[0][0] <= received:           # state so far is the state at those times
                t, tk = heapq.heappop(heap)
                answers[(tk, t)] = last_top.get(tk)
            if rtype in ("orderbook_snapshot", "orderbook_delta"):
                tk = rec["msg"]["market_ticker"]
                book = books.setdefault(tk, BK.Book(tk))
                if rtype == "orderbook_snapshot":
                    book.apply_snapshot(rec["msg"], received)
                else:
                    if rec.get("seq_status", "").startswith("gap") or rec.get("seq_status") == "reset-or-duplicate":
                        book.invalidate()
                    book.apply_delta(rec["msg"], received)
                last_top[tk] = book.top()
            elif rtype in ("gap_invalidated", "connected"):
                for b in books.values():
                    b.invalidate()
                last_top = {}
    return lambda tk, t: answers.get((tk, t))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--shadow-dir", default=str(SHADOW_DIR))
    ap.add_argument("--record-dir", default=str(RECORD_DIR))
    ap.add_argument("--out", default=str(OUT_DIR / "shadow_scores_summary.json"))
    args = ap.parse_args(argv)
    forecasts = load_shadow(Path(args.shadow_dir))
    queries = {}
    for f in forecasts:
        if f.get("abstain") or not f.get("market_ticker") or f.get("decision_t") is None:
            continue
        queries.setdefault(f["market_ticker"], []).extend([f["decision_t"], f["decision_t"] + (f.get("horizon_s") or 0)])
    recs = select_recordings(glob.glob(os.path.join(args.record_dir, "ws_*.jsonl*")), forecasts)
    lookup = books_lookup(recs, queries)
    results = score(forecasts, lookup)
    summary = summarize(results)
    OUT = Path(args.out)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    payload = {"schema": "road90-shadow-score/1", "forecasts": len(forecasts), "recordings": len(recs),
               "summary": summary, "research_only": True,
               "note": "Descriptive prospective scoring of shadow forecasts. No model is trained or tuned on these results."}
    OUT.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(payload["summary"], indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
