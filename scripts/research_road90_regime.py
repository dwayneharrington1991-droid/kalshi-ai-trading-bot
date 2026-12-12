"""Engine F regime features (DEVELOPMENT ONLY; features only, no forecast, no model).

All features use only observations at or before the decision time t (causal), from one reference price series.
  range_position(t, L)  : (p_t - min) / (max - min) over the trailing L seconds; None if the range is flat or history is short.
  momentum(t, L)        : log(p_t / p_{t-L}) over the trailing L seconds.
  realized_vol(t, L)    : sample std of consecutive 1-second log returns over the trailing L seconds, per sqrt(second).
  momentum_x_vol(t, L)  : momentum(t, L) * realized_vol(t, L)  (literal product, as the requirement names it).
A low price is not an input anywhere, so no feature can respond to price level alone.
"""
from __future__ import annotations

import bisect
import math
import statistics as st


def _window(times, prices, t, L):
    lo = bisect.bisect_left(times, t - L)
    hi = bisect.bisect_right(times, t)
    return times[lo:hi], prices[lo:hi]


def range_position(times, prices, t, L):
    _, w = _window(times, prices, t, L)
    if len(w) < 2:
        return None
    lo, hi = min(w), max(w)
    if hi - lo <= 0:
        return None
    return (w[-1] - lo) / (hi - lo)


def momentum(times, prices, t, L):
    tw, pw = _window(times, prices, t, L)
    if len(pw) < 2 or tw[0] > t - L + 1.0:
        return None
    return math.log(pw[-1] / pw[0])


def realized_vol(times, prices, t, L):
    tw, pw = _window(times, prices, t, L)
    if len(pw) < 3:
        return None
    # sample at 1-second grid: last price at or before each whole second
    grid = []
    k = math.ceil(tw[0])
    j = 0
    while k <= tw[-1]:
        while j + 1 < len(tw) and tw[j + 1] <= k:
            j += 1
        grid.append(pw[j])
        k += 1
    if len(grid) < 3:
        return None
    rets = [math.log(grid[i] / grid[i - 1]) for i in range(1, len(grid)) if grid[i - 1] > 0 and grid[i] > 0]
    if len(rets) < 2:
        return None
    return st.stdev(rets)


def momentum_x_vol(times, prices, t, L):
    m = momentum(times, prices, t, L)
    v = realized_vol(times, prices, t, L)
    if m is None or v is None:
        return None
    return m * v
