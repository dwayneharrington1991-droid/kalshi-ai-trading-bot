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


def ask_series_from_recordings(paths) -> dict:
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
                series.setdefault(tk, []).append((received, float(top["ask"])))
    return series
