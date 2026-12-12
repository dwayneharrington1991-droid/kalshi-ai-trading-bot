"""Feeds recorded market messages into the low-latency worker (R90-235). DEVELOPMENT ONLY. Research records only.

Replays a recording through the same book logic as the research pipeline and calls Worker.on_tick for every
two-sided top-of-book update. The live feed will use the same entry point once it is connected. No orders, no alerts.
"""
from __future__ import annotations

import json
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_book as BK  # noqa: E402
import research_road90_lowlatency as LL  # noqa: E402


class GzipTail:
    """Incremental reader for a gzip file that is still being written (the live .partial recording).
    Decompresses only new bytes; yields complete JSON lines; a partial last line waits for the next poll."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.offset = 0
        self.buf = b""
        self.dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
        self.text = ""

    def poll(self) -> list:
        with open(self.path, "rb") as fh:
            fh.seek(self.offset)
            chunk = fh.read()
        self.offset += len(chunk)
        if not chunk:
            return []
        out = self.dec.decompress(chunk)
        self.text += out.decode("utf-8", "replace")
        lines = self.text.split("\n")
        self.text = lines.pop()             # incomplete last line stays buffered
        recs = []
        for line in lines:
            if line.strip():
                try:
                    recs.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return recs


def drive_records(records, worker: LL.Worker, books: dict | None = None, emit_from: float = 0.0) -> int:
    """Apply records to their markets' books and feed every valid top to the worker. Returns ticks delivered.
    Pass the same `books` dict across batches: book state must persist between polls (90198 bug fix: a fresh dict per
    poll dropped every snapshot, so later deltas never formed a valid book and no ticks were produced)."""
    if books is None:
        books = {}
    delivered = 0
    for rec in records:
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
        if top is not None and received >= emit_from:       # older records only update the books (backlog catch-up)
            worker.on_tick(tk, received, float(top["bid"]), float(top["ask"]))
            delivered += 1
        elif top is not None and hasattr(worker, "seed"):
            worker.seed(tk, received, float(top["bid"]), float(top["ask"]))   # backlog feeds the mid history only
    return delivered


def drive(recording: Path, worker: LL.Worker) -> int:
    """Replay a finished or partial recording through the worker."""
    return drive_records(BK.iter_records(Path(recording)), worker)
