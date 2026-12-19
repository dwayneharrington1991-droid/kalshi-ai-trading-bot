"""Executed-trade parsing, recording and CVD (R90-114, R90-115). DEVELOPMENT ONLY.

Field names are the ones observed in captured trade-channel messages (7,528 captured, tests/records only):
  trade_id, market_ticker, yes_price_dollars (str), no_price_dollars (str), count_fp (str), taker_side,
  taker_outcome_side, taker_book_side, is_block_trade (bool), ts (int seconds), ts_ms (int).

UNVERIFIED (owner item 90149, not yet checked against official docs): which of taker_side / taker_outcome_side /
taker_book_side means the aggressive BUYER. CVD uses the mapping TAKER_BUY_SIDE (book-aligned evidence, R90-202; not in official docs).
Every record keeps all raw taker fields, so the mapping can be changed later without re-recording.
"""
from __future__ import annotations

import math

TAKER_BUY_SIDE = "yes"          # taker_side == "yes" = aggressive buy of YES. Book-aligned evidence (R90-202, scripts/research_road90_taker_verify.py): ~92% of taker_side=yes trades print at the YES ask. Not stated in official docs.
REQUIRED = ("trade_id", "market_ticker", "yes_price_dollars", "no_price_dollars", "count_fp", "taker_side",
            "taker_outcome_side", "taker_book_side", "is_block_trade", "ts", "ts_ms")


class TradeRefused(ValueError):
    pass


def parse_trade(msg: dict, received_at: float) -> dict:
    missing = [k for k in REQUIRED if k not in msg]
    if missing:
        raise TradeRefused(f"missing fields: {missing}")
    try:
        yes = float(msg["yes_price_dollars"])
        no = float(msg["no_price_dollars"])
        count = float(msg["count_fp"])
    except (TypeError, ValueError):
        raise TradeRefused("non-numeric price or count") from None
    if not (0.0 < yes < 1.0) or not (0.0 < no < 1.0):
        raise TradeRefused("price outside (0, 1)")
    if not math.isfinite(count) or count <= 0:
        raise TradeRefused("count must be positive")
    if msg["taker_side"] not in ("yes", "no"):
        raise TradeRefused("taker_side must be yes or no")
    if not isinstance(msg["is_block_trade"], bool):
        raise TradeRefused("is_block_trade must be boolean")
    return {"trade_id": str(msg["trade_id"]), "ticker": str(msg["market_ticker"]), "yes_price": yes,
            "no_price": no, "count": count, "taker_side": msg["taker_side"],
            "taker_outcome_side": msg["taker_outcome_side"], "taker_book_side": msg["taker_book_side"],
            "is_block": msg["is_block_trade"], "ts": int(msg["ts"]), "ts_ms": int(msg["ts_ms"]),
            "received_at": float(received_at), "raw": dict(msg)}


class TradeStore:
    """Deduplicates by trade_id; keeps arrival order."""
    def __init__(self):
        self.seen = set()
        self.trades = []
        self.duplicates = 0

    def add(self, msg: dict, received_at: float) -> bool:
        t = parse_trade(msg, received_at)
        if t["trade_id"] in self.seen:
            self.duplicates += 1
            return False
        self.seen.add(t["trade_id"])
        self.trades.append(t)
        return True


def cvd_series(trades: list) -> list:
    """Causal cumulative delta in arrival order: each point uses only trades received at or before it."""
    out, running = [], 0.0
    for t in sorted(trades, key=lambda x: (x["received_at"], x["trade_id"])):
        sign = 1.0 if t["taker_side"] == TAKER_BUY_SIDE else -1.0
        running += sign * t["count"]
        out.append({"received_at": t["received_at"], "cvd": running, "mapping": "UNVERIFIED"})
    return out


def cvd_window(trades: list, t: float, window_s: float, coverage_start: float):
    """Causal signed volume over (t - window_s, t]; uses only trades received at or before t.

    Returns None (MISSING, never zero) when trade coverage does not reach back to t - window_s, so a feature
    built from a partial trade history cannot masquerade as a genuine zero. ``coverage_start`` is the earliest
    receipt time at which the trade channel was verified live.
    """
    if t - window_s < coverage_start:
        return None
    total = 0.0
    for tr in trades:
        ts = tr["received_at"]
        if t - window_s < ts <= t:
            sign = 1.0 if tr["taker_side"] == TAKER_BUY_SIDE else -1.0
            total += sign * tr["count"]
    return total
