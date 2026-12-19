"""Developing-reversal detector for the final 120 s and 60 s (DEVELOPMENT ONLY; fixed rules, causal).

Uses ONLY decision-time book data: the side's executable ask and the size at that ask, sampled no later than t.
No trade-channel or other trade-derived feature is read. Both sides are handled by the same rule on that side's
own executable ask (UP = YES ask; DOWN = NO ask, which is 1 - YES bid).

Rule, all required:
  1. window: 0 < seconds_to_close <= window_s, with window_s in {120, 60}
  2. momentum: executable ask(t) - executable ask(t - 15 s) >= MOVE_MIN (0.02 dollars, absolute)
  3. depth: size at the executable ask (within one cent) >= MIN_DEPTH (10 contracts), observed at t
  4. both samples exist (no history, no trigger)
A LOW PRICE ALONE NEVER TRIGGERS: the rule is an absolute move and a depth floor, and has no price term.
"""
from __future__ import annotations

import bisect
import math

ALLOWED_WINDOWS = (120, 60)
LOOKBACK_S = 15.0
MOVE_MIN = 0.02
MIN_DEPTH = 10.0
MAX_AGE_S = 5.0


def _at_or_before(times, values, t):
    i = bisect.bisect_right(times, t) - 1
    return None if i < 0 else (times[i], values[i])


def detect(samples: dict, t: float, close_t: float, window_s: int, side: str) -> dict:
    """samples: {'times': [...], 'ask': [...], 'depth': [...]} for ONE side, time-sorted, decision-time only.
    Returns {'fired': bool, 'side': side, 'reasons': [...]}; reasons explain every failed condition."""
    if side not in ("UP", "DOWN"):
        raise ValueError("side must be UP or DOWN")
    if window_s not in ALLOWED_WINDOWS:
        raise ValueError("window_s must be 120 or 60")
    return developing(samples, t, close_t, window_s, side)


def developing(samples: dict, t: float, close_t: float, window_s: int, side: str) -> dict:
    if side not in ("UP", "DOWN") or not all(math.isfinite(x) for x in (t, close_t, window_s)) or window_s <= 0:
        raise ValueError("invalid developing-reversal decision")
    reasons = []
    remaining = close_t - t
    if not (0.0 < remaining <= window_s):
        reasons.append(f"outside window: {remaining:.1f} s to close")
    now = _at_or_before(samples["times"], samples["ask"], t)
    then = _at_or_before(samples["times"], samples["ask"], t - LOOKBACK_S)
    depth = _at_or_before(samples["times"], samples["depth"], t)
    if now is None or then is None or depth is None:
        reasons.append("no decision-time history")
    elif (t - now[0] > MAX_AGE_S or t - LOOKBACK_S - then[0] > MAX_AGE_S
            or not all(math.isfinite(row[1]) for row in (now, then, depth))
            or not (0 < now[1] < 1 and 0 < then[1] < 1)):
        reasons.append("stale or invalid decision-time quote")
    else:
        move = now[1] - then[1]
        if move < MOVE_MIN:
            reasons.append(f"move {move:.4f} below {MOVE_MIN}")
        if depth[1] < MIN_DEPTH:
            reasons.append(f"depth {depth[1]:g} below {MIN_DEPTH:g}")
    return {"fired": not reasons, "side": side, "window_s": window_s, "reasons": reasons}
