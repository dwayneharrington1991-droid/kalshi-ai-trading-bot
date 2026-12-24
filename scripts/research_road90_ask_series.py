"""Executable YES-ask series from recordings (R90-190). DEVELOPMENT ONLY. Research only.

For each market, replays the recorded book (same validity rules as research_road90_book.Book; a gap, reconnect or
invalidation clears the state) and emits (receipt_time, executable YES ask) whenever the book is valid with a two-sided
top. Labels are built from these series by research_road90_labelled_loader; nothing here predicts anything.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_book as BK  # noqa: E402


def top_series_from_recordings(paths) -> dict:
    """{ticker: [(receipt_time, yes_bid, yes_ask), ...]} from valid two-sided books only."""
    books: dict = {}
    series: dict = {}
    for path in sorted(paths):
        for rec in BK.iter_records(Path(path)):
            rtype = rec.get("type")
            received = float(rec.get("received_at", 0.0))
            msg = rec.get("msg") or {}
            if rtype in ("gap_invalidated", "connected"):
                for b in books.values():
                    b.invalidate()
                continue
            tk = msg.get("market_ticker")
            if not tk:
                continue
            if rtype == "orderbook_snapshot":
                book = books.setdefault(tk, BK.Book(tk))
                book.apply_snapshot(msg, received)
            elif rtype == "orderbook_delta":
                book = books.setdefault(tk, BK.Book(tk))
                if str(rec.get("seq_status", "")).startswith("gap") or rec.get("seq_status") == "reset-or-duplicate":
                    book.invalidate()
                book.apply_delta(msg, received)
            else:
                continue
            top = books[tk].top()
            if top is not None:
                series.setdefault(tk, []).append((received, float(top["bid"]), float(top["ask"])))
    return series


def ask_series_from_recordings(paths) -> dict:
    """Executable YES ask series: {ticker: [(t, yes_ask)]}."""
    return {tk: [(t, a) for t, _, a in v] for tk, v in top_series_from_recordings(paths).items()}


def side_ask_series(top_series: list, side: str) -> list:
    """Executable ASK for the side bought. YES: yes_ask. NO: 1 - yes_bid (the NO ask). Never mixes the two."""
    if side == "yes":
        return [(t, a) for t, _, a in top_series]
    if side == "no":
        return [(t, round(1.0 - b, 4)) for t, b, _ in top_series]
    raise ValueError("side must be yes or no")
