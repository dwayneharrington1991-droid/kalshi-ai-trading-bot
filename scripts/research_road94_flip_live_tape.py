"""Live quote adapter for the PR #49 FLIP specialists (90286). RESEARCH ONLY.

Turns replayed Kalshi order-book states into the quote-row format that research_scalp_execution_audit.price() and
research_road90_reversal_events.continuous_points() consume:
  t          seconds since the market opened (0..900), on the receipt clock of the recorder
  quote_age  seconds between observation and receipt; here observation and receipt are the same recorder clock, so 0
  ua/uas     UP (YES) executable ask and the size resting at it     ua = 1 - max(NO bid)   uas = NO size at max(NO)
  ub/ubs     UP (YES) executable bid and its size                   ub = max(YES bid)      ubs = YES size at max(YES)
  da/das     DOWN (NO) executable ask and its size                  da = 1 - max(YES bid)  das = YES size at max(YES)
  db/dbs     DOWN (NO) executable bid and its size                  db = 1 - YES ask       dbs = NO size at max(NO)
Rows are only emitted when both books are valid. The exchange clock is not used: it is not the same clock as the
recorder, so using it would misstate receipt latency. Nothing is inferred for a missing side.
"""
from __future__ import annotations

from collections import deque
from decimal import Decimal

ROW_WINDOW_S = 30.0          # bounded rolling buffer per market (owner: bounded memory)
MARKET_SECONDS = 900.0


def quote_row(book, opened_epoch: float, received: float):
    """Quote row for one book state at receipt time `received`, or None if either side is empty or the book is invalid."""
    if book is None or not book.valid or not book.yes or not book.no:
        return None
    yes_bid = max(book.yes)
    no_bid = max(book.no)
    yes_ask = round(1.0 - no_bid, 4)
    no_ask = round(1.0 - yes_bid, 4)
    if yes_bid > yes_ask or no_bid > no_ask:           # crossed book: not executable, never repaired
        return None
    t = received - opened_epoch
    if not 0.0 <= t < MARKET_SECONDS:
        return None
    return {
        "t": round(t, 6), "quote_age": 0.0,
        "ua": yes_ask, "uas": float(book.no[no_bid]),
        "ub": yes_bid, "ubs": float(book.yes[yes_bid]),
        "da": no_ask, "das": float(book.yes[yes_bid]),
        "db": no_bid, "dbs": float(book.no[no_bid]),
    }


class RollingTape:
    """Per-market rows for the last ROW_WINDOW_S seconds, bounded in memory."""

    def __init__(self, window_s: float = ROW_WINDOW_S):
        self.window_s = window_s
        self.rows: dict = {}

    def add(self, ticker: str, row: dict | None):
        if row is None:
            return
        q = self.rows.setdefault(ticker, deque())
        q.append(row)
        while q and row["t"] - q[0]["t"] > self.window_s:
            q.popleft()

    def tape(self, ticker: str) -> list:
        return list(self.rows.get(ticker, ()))
