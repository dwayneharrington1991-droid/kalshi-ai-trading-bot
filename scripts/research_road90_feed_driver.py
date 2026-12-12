"""Feeds recorded market messages into the low-latency worker (R90-235). DEVELOPMENT ONLY. Research records only.

Replays a recording through the same book logic as the research pipeline and calls Worker.on_tick for every
two-sided top-of-book update. The live feed will use the same entry point once it is connected. No orders, no alerts.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_book as BK  # noqa: E402
import research_road90_lowlatency as LL  # noqa: E402


def drive(recording: Path, worker: LL.Worker) -> int:
    """Apply each record to its market's book and feed every valid top to the worker. Returns ticks delivered."""
    books: dict = {}
    delivered = 0
    for rec in BK.iter_records(recording):
        rtype = rec.get("type")
        received = float(rec.get("received_at", 0.0))
        if rtype in ("gap_invalidated", "connected"):
            for b in books.values():
                b.invalidate()
            continue
        msg = rec.get("msg") or {}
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
            worker.on_tick(tk, received, float(top["bid"]), float(top["ask"]))
            delivered += 1
    return delivered
