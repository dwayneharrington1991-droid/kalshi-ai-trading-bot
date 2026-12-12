"""Full-depth order-book features from the exact-decimal Book (R90-204). Research only, causal.

All inputs are the decision-time book state; nothing is looked ahead. Sizes are exact decimals inside the book and
are converted to float only at output. A missing or one-sided book returns None, never zero.

Definitions (YES perspective):
  bid levels  = resting YES buys (book.yes): price p, size s
  ask levels  = resting NO buys at price q, which are YES offers at 1 - q (book.no)
  imbalance_k = (bid depth over top k levels - ask depth over top k levels) / (sum of both), in [-1, 1]
  bid_wall    = the bid level with the largest size among the top k; ask_wall likewise on the ask side
  depletion   = fraction of a wall's size removed between two observations (0 if it grew or was absent)
"""
from __future__ import annotations

from decimal import Decimal

from research_road90_book import Book


def _top(levels: dict, k: int, reverse: bool):
    return sorted(levels.items(), key=lambda kv: kv[0], reverse=reverse)[:k]


def depth_features(book: Book, k: int = 10):
    if not book.valid or k < 1:
        return None
    bids = _top(book.yes, k, reverse=True)     # highest YES bids first
    asks = _top(book.no, k, reverse=True)      # highest NO bids = lowest YES asks first
    if not bids or not asks:
        return None
    bid_depth = sum(s for _, s in bids)
    ask_depth = sum(s for _, s in asks)
    total = bid_depth + ask_depth
    if total <= 0:
        return None
    bid_wall_p, bid_wall_s = max(bids, key=lambda kv: kv[1])
    ask_wall_q, ask_wall_s = max(asks, key=lambda kv: kv[1])
    return {
        "depth_bid_k": float(bid_depth),
        "depth_ask_k": float(ask_depth),
        "imbalance_k": float((bid_depth - ask_depth) / total),
        "bid_wall_price": float(bid_wall_p),
        "bid_wall_size": float(bid_wall_s),
        "ask_wall_price": round(1.0 - float(ask_wall_q), 4),
        "ask_wall_size": float(ask_wall_s),
        "bid_levels": [float(p) for p, _ in bids],
        "ask_levels": [round(1.0 - float(q), 4) for q, _ in asks],
    }


def wall_depletion(prev_size, cur_size):
    """Fraction of a wall removed between two observations, in [0, 1]. None if there was no prior wall."""
    if prev_size is None or prev_size <= 0:
        return None
    if cur_size is None or cur_size >= prev_size:
        return 0.0
    return float(1 - Decimal(str(cur_size)) / Decimal(str(prev_size)))
