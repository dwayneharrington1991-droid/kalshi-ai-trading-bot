"""Order-book reconstruction from the research WebSocket recording (causal, read-only).

Input: records written by research_road90_ws_recorder.py (orderbook_snapshot, orderbook_delta,
ticker, gap markers). Output: per-market book state after each message, with a validity flag.

Kalshi binary-market conventions used here:
  - YES bids are resting YES buy orders. Best YES bid = highest YES price with positive size.
  - NO bids are resting NO buy orders. A NO bid at price p is a YES ask at 1 - p, so
    best YES ask = 1 - (highest NO price with positive size).
A gap in a market's sequence invalidates that book until the next snapshot for it arrives.
Nothing is filled or estimated: missing levels stay missing.
"""
from __future__ import annotations

import gzip
import json
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path


@dataclass
class Book:
    ticker: str
    yes: dict = field(default_factory=dict)  # price (float, dollars) -> size
    no: dict = field(default_factory=dict)
    valid: bool = False
    last_clock: int | None = None
    last_received: float | None = None

    def apply_snapshot(self, msg: dict, received: float) -> None:
        # Sizes are exact decimals: float accumulation left residual levels and crossed books (R90-202, 90166).
        self.yes = {round(float(p), 4): Decimal(s) for p, s in msg.get("yes_dollars_fp", []) if Decimal(s) > 0}
        self.no = {round(float(p), 4): Decimal(s) for p, s in msg.get("no_dollars_fp", []) if Decimal(s) > 0}
        self.valid = True
        self.last_clock = msg.get("clock")
        self.last_received = received

    def apply_delta(self, msg: dict, received: float) -> None:
        if not self.valid:
            return  # never apply deltas to an unsynchronized book
        side = self.yes if msg["side"] == "yes" else self.no
        price = round(float(msg["price_dollars"]), 4)
        size = side.get(price, Decimal(0)) + Decimal(msg["delta_fp"])
        if size <= 0:
            side.pop(price, None)
        else:
            side[price] = size
        self.last_clock = msg.get("clock")
        self.last_received = received

    def invalidate(self) -> None:
        self.valid = False

    def best_yes_bid(self):
        return max(self.yes) if self.yes else None

    def best_yes_ask(self):
        return round(1.0 - max(self.no), 4) if self.no else None

    def top(self) -> dict | None:
        """Top-of-book snapshot for features. None when the book is invalid or one side is empty."""
        if not self.valid:
            return None
        bid, ask = self.best_yes_bid(), self.best_yes_ask()
        if bid is None or ask is None:
            return None
        return {
            "bid": bid,
            "ask": ask,
            "spread": round(ask - bid, 4),
            "bid_size": float(self.yes[bid]),
            "ask_size": float(self.no[round(1.0 - ask, 4)]),
        }


def iter_records(path: Path):
    """Yield records from a recording file. A partially written last line is ignored; files still
    being written are read up to their last complete flush."""
    with path.open("rb") as raw:
        signature = raw.read(2)
        raw.seek(0)
        stream = gzip.GzipFile(fileobj=raw) if signature == b"\x1f\x8b" else raw
        try:
            while line := stream.readline(1024 * 1024 + 1):
                if len(line) > 1024 * 1024:
                    raise ValueError("recording row exceeds streaming budget")
                if not line.endswith(b"\n"):
                    break
                if line.strip():
                    try:
                        yield json.loads(line)
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        continue
        except EOFError:
            if not path.name.endswith(".partial"):
                raise
        finally:
            if stream is not raw:
                stream.close()


def replay(paths) -> dict:
    """Replay recordings in file order. Returns {ticker: Book} and per-message events for each ticker."""
    books: dict = {}
    events: list = []
    for path in sorted(paths):
        for rec in iter_records(Path(path)):
            rtype = rec.get("type")
            received = float(rec.get("received_at", 0.0))
            if rtype == "orderbook_snapshot":
                ticker = rec["msg"]["market_ticker"]
                book = books.setdefault(ticker, Book(ticker))
                book.apply_snapshot(rec["msg"], received)
                events.append((received, ticker, "snapshot"))
            elif rtype == "orderbook_delta":
                ticker = rec["msg"]["market_ticker"]
                book = books.setdefault(ticker, Book(ticker))
                if rec.get("seq_status", "").startswith("gap") or rec.get("seq_status") == "reset-or-duplicate":
                    book.invalidate()
                book.apply_delta(rec["msg"], received)
                events.append((received, ticker, "delta"))
            elif rtype == "gap_invalidated":
                for book in books.values():
                    book.invalidate()
            elif rtype == "connected":
                for book in books.values():
                    book.invalidate()  # a new connection carries no state from the old one
    return books, events


# ---- software-correctness fixtures (synthetic, for tests only; never used as predictions) ----

def _fixture_book() -> Book:
    b = Book("T")
    b.apply_snapshot({"yes_dollars_fp": [["0.40", "100"], ["0.41", "50"]],
                      "no_dollars_fp": [["0.55", "80"], ["0.56", "20"]], "clock": 1}, 0.0)
    return b
