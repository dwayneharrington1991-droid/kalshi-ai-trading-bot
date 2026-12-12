"""Causal feature and label dataset from the high-resolution recording (research only).

Decision points: every DECISION_STEP seconds on each market's observed book, only when the book is
valid and the YES ask lies in the entry band. Features use only messages received at or before the
decision time. Labels look forward and are never used as features.

Label definition (bid touch, not a fill):
  hit_H_T = 1 if the observed YES bid reaches entry_ask + T/100 at any point within H seconds
  after the decision, for horizon H in HORIZONS and target T in TARGET_CENTS.
A decision is excluded from a horizon when the market's observed stream ends before that horizon
(unresolved). Nothing is filled, estimated or backfilled.

The seconds-remaining feature is approximate: the market's open time is not in the recording, so
time is measured from the first observed message of that market. This is stated in the output.
"""
from __future__ import annotations

import bisect
import json
from pathlib import Path

from research_road90_book import Book, iter_records

DECISION_STEP = 15.0
ENTRY_LOW, ENTRY_HIGH = 0.35, 0.45
TARGET_CENTS = (25, 30)          # +25c and +30c: 35-45 entry toward 60-75
HORIZONS = (180, 240, 300)
MOMENTUM_WINDOWS = (30, 60, 120, 180)
MAX_COVERAGE_GAP_S = 10.0        # longer unobserved stretches make a horizon unresolved


def build(paths) -> list:
    """Return a list of decision rows (dicts). Chronological within each market."""
    series: dict = {}   # ticker -> list of (received, bid, ask, bid_size, ask_size)
    first_seen: dict = {}
    books: dict = {}
    rows_pending: dict = {}
    for path in sorted(paths):
        for rec in iter_records(Path(path)):
            rtype = rec.get("type")
            received = float(rec.get("received_at", 0.0))
            if rtype in ("connected", "gap_invalidated"):
                for b in books.values():
                    b.invalidate()
                continue
            if rtype not in ("orderbook_snapshot", "orderbook_delta"):
                continue
            ticker = rec["msg"].get("market_ticker")
            if not ticker:
                continue
            first_seen.setdefault(ticker, received)
            book = books.setdefault(ticker, Book(ticker))
            if rtype == "orderbook_snapshot":
                book.apply_snapshot(rec["msg"], received)
            else:
                if rec.get("seq_status", "").startswith("gap") or rec.get("seq_status") == "reset-or-duplicate":
                    book.invalidate()
                book.apply_delta(rec["msg"], received)
            top = book.top()
            if top is None:
                continue
            s = series.setdefault(ticker, [])
            point = (received, top["bid"], top["ask"], top["bid_size"], top["ask_size"])
            if not s or received - s[-1][0] >= 0.5:
                s.append(point)
    rows = []
    for ticker, s in series.items():
        rows.extend(_decisions(ticker, s, first_seen[ticker]))
    return rows


def _at_or_before(times: list, t: float) -> int:
    return bisect.bisect_right(times, t) - 1


def _decisions(ticker: str, s: list, opened: float) -> list:
    times = [p[0] for p in s]
    out = []
    if not s:
        return out
    t = s[0][0] + DECISION_STEP
    last = s[-1][0]
    while t <= last:
        i = _at_or_before(times, t)
        _, bid, ask, bid_size, ask_size = s[i]
        if ENTRY_LOW <= ask <= ENTRY_HIGH and i >= 0:
            feats = {
                "ticker": ticker, "t": round(t, 3), "elapsed_s": round(t - opened, 1),
                "bid": bid, "ask": ask, "spread": round(ask - bid, 4),
                "bid_size": bid_size, "ask_size": ask_size,
                "imbalance": round((bid_size - ask_size) / (bid_size + ask_size), 4)
                if bid_size + ask_size > 0 else 0.0,
            }
            for w in MOMENTUM_WINDOWS:
                j = _at_or_before(times, t - w)
                feats[f"mom_{w}s"] = round(bid - s[j][1], 4) if j >= 0 else None
            labels = {}
            for H in HORIZONS:
                if last < t + H:
                    continue  # unresolved: the stream ends before the horizon
                end = bisect.bisect_right(times, t + H)
                window = times[i:end] + [t + H]
                if max(b - a for a, b in zip(window, window[1:])) > MAX_COVERAGE_GAP_S:
                    continue  # unresolved: the book was not observable for part of the horizon
                future_bids = [p[1] for p in s[i + 1:end]]
                for T in TARGET_CENTS:
                    target = round(ask + T / 100.0, 4)
                    labels[f"hit_{H}s_{T}c"] = int(any(b >= target - 1e-9 for b in future_bids))
            if labels:
                out.append({**feats, **labels})
        t += DECISION_STEP
    return out


def write_jsonl(rows: list, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
