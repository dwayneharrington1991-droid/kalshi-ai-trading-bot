"""Command 90146: extreme reversals down to 0.1 cent where executable (DEVELOPMENT ONLY; NOT evaluated).

Prices are dollars. The extreme band is a side's executable ask below 0.10. Within it:
  - the price must lie on the observed extreme tick grid: multiples of 0.001 in (0, 0.10); 0.1 cent = 0.001 is the smallest
  - depth >= 10 contracts at that ask (executable), observed at t
  - the side's ask must move >= EXTREME_MOVE_MIN (0.005 dollars, PROPOSED; not registered, not derived from outcomes)
    over the 15 s lookback
  - window: 0 < seconds_to_close <= 120 (prioritised: 60-120 s); a firing in the final 60 s is returned with its window
Outside the extreme band the standard rule applies (move >= 0.02). A LOW PRICE ALONE NEVER TRIGGERS.
Qualified firings are passed to research_road90_emission.on_detection at once (send-immediately path).
"""
from __future__ import annotations

import bisect

LOOKBACK_S = 15.0
EXTREME_BAND = 0.10
TICK_EXTREME = 0.001
EXTREME_MOVE_MIN = 0.005   # PROPOSED threshold, not registered
MIN_DEPTH = 10.0
WINDOWS = (120, 60)


def _at_or_before(times, values, t):
    i = bisect.bisect_right(times, t) - 1
    return None if i < 0 else (times[i], values[i])


def on_tick_grid(price: float) -> bool:
    k = round(price / TICK_EXTREME)
    return k >= 1 and abs(k * TICK_EXTREME - price) < 1e-9 and price < EXTREME_BAND


def detect_extreme(samples: dict, t: float, close_t: float, window_s: int, side: str) -> dict:
    if side not in ("UP", "DOWN"):
        raise ValueError("side must be UP or DOWN")
    if window_s not in WINDOWS:
        raise ValueError("window_s must be 120 or 60")
    reasons = []
    remaining = close_t - t
    if not (0.0 < remaining <= window_s):
        reasons.append(f"outside window: {remaining:.1f} s to close")
    now = _at_or_before(samples["times"], samples["ask"], t)
    then = _at_or_before(samples["times"], samples["ask"], t - LOOKBACK_S)
    depth = _at_or_before(samples["times"], samples["depth"], t)
    if now is None or then is None or depth is None:
        reasons.append("no decision-time history")
    else:
        price = now[1]
        if price >= EXTREME_BAND:
            reasons.append("not in extreme band")
        elif not on_tick_grid(price):
            reasons.append(f"price {price} off the 0.001 extreme tick grid")
        move = price - then[1]
        if move < EXTREME_MOVE_MIN:
            reasons.append(f"move {move:.4f} below {EXTREME_MOVE_MIN}")
        if depth[1] < MIN_DEPTH:
            reasons.append(f"depth {depth[1]:g} below {MIN_DEPTH:g}")
    return {"fired": not reasons, "side": side, "window_s": window_s, "reasons": reasons,
            "price": None if now is None else now[1], "status": "PROPOSED_THRESHOLD_NOT_EVALUATED"}
