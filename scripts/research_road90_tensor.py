"""Kalshi depth tensor compatible with the engine's (W, 10 levels, 5 channels) layout.

Channel layout per level (matches research_engine_c.tensor_at):
  0 bid price (YES)          1 log1p(bid size)
  2 ask price (YES ask = 1 - NO bid)   3 log1p(ask size)
  4 mid log-return of the second, x1e4 (same for every level)

Level i is the i-th best YES bid and the i-th lowest YES ask. Missing levels are padded with zeros and counted
in the returned audit, so a thin book is visible rather than silently filled.
Alignment: each grid second uses the latest book state received at or before that second; a grid second with
no state, or whose state is older than MAX_AGE_S, makes the whole window invalid (None), as in the engine.
Development tool only: the tensor is a feature definition, not a validated model input.
"""
from __future__ import annotations

import bisect
import math

import numpy as np

N_LEVELS = 10
CHANNELS = 5
MAX_AGE_S = 2.0


def levels_from_book(yes: dict, no: dict, n: int = N_LEVELS):
    """Return (n, 4) array [bid_px, bid_sz, ask_px, ask_sz] and the count of real levels per side."""
    bids = sorted(yes.items(), key=lambda kv: -kv[0])[:n]
    asks = sorted(((round(1.0 - p, 4), s) for p, s in no.items()), key=lambda kv: kv[0])[:n]
    out = np.zeros((n, 4), dtype=np.float64)
    for i, (p, s) in enumerate(bids):
        out[i, 0], out[i, 1] = p, s
    for i, (p, s) in enumerate(asks):
        out[i, 2], out[i, 3] = p, s
    return out, (len(bids), len(asks))


def mid_of(levels: np.ndarray):
    bid, ask = levels[0, 0], levels[0, 2]
    if bid <= 0 or ask <= 0:
        return None
    return (bid + ask) / 2.0


def window_at(states, T: float, W: int = 100):
    """states: list of (received_epoch, levels (10,4)) sorted by time. Returns (W, 10, 5) float32 and audit, or None."""
    times = [s[0] for s in states]
    grid = [T - (W - 1 - k) for k in range(W)]
    rows, mids, audit = [], [], {"real_bid_levels": [], "real_ask_levels": []}
    for g in grid:
        i = bisect.bisect_right(times, g) - 1
        if i < 0 or g - times[i] > MAX_AGE_S:
            return None, {"reason": "no_fresh_state", "at": g}
        lv = states[i][1]
        mid = mid_of(lv)
        if mid is None:
            return None, {"reason": "one_sided_book", "at": g}
        rows.append(lv)
        mids.append(mid)
    x = np.stack(rows).astype(np.float32)  # (W, 10, 4)
    x[:, :, 1] = np.log1p(x[:, :, 1])
    x[:, :, 3] = np.log1p(x[:, :, 3])
    mids = np.asarray(mids, dtype=np.float64)
    r = np.diff(np.log(mids), prepend=math.log(mids[0])) * 1e4
    rr = np.repeat(r[:, None, None], N_LEVELS, axis=1).astype(np.float32)
    return np.concatenate([x, rr], axis=2), audit


def levels_if_valid(book):
    """Engine input path: top-of-book levels only from a VALID book. An invalid book (after a gap, reconnect or
    unsynchronized state) returns None, matching research_road90_book.Book.top(). Without this check the engine path
    would read stale price levels that the converter treats as unusable."""
    if not getattr(book, "valid", False):
        return None
    levels, _ = levels_from_book(book.yes, book.no)
    if levels[0, 0] <= 0 or levels[0, 2] <= 0:
        return None
    return levels
