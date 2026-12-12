"""Lead time from a warning to the first significant contract-price move, per event (DEVELOPMENT ONLY).

For one warning (time t_w, side price p_w), the first significant move is the first later sample whose side price is
at least MOVE_SIGNIFICANT above p_w (same direction as the warning). Lead time = that sample's time - t_w.
If no such move occurs within HORIZON_S, the event is CENSORED (no move observed) and gets no lead time.
Nothing is pooled across events here; the caller gets one record per event.
"""
from __future__ import annotations

import bisect

MOVE_SIGNIFICANT = 0.02
HORIZON_S = 300.0


def measure(warn_t: float, warn_price: float, times: list, prices: list, horizon_s: float = HORIZON_S) -> dict:
    if len(times) != len(prices):
        raise ValueError("times and prices must have equal length")
    if not (0.0 < warn_price < 1.0):
        raise ValueError("warning price must satisfy 0 < p < 1")
    start = bisect.bisect_right(times, warn_t)
    if start >= len(times):
        return {"warn_t": warn_t, "warn_price": warn_price, "status": "NO_DATA_AFTER_WARNING",
                "lead_s": None, "move_dollars": None}
    target = warn_price + MOVE_SIGNIFICANT
    for i in range(start, len(times)):
        if times[i] - warn_t > horizon_s:
            break
        if prices[i] >= target - 1e-12:
            return {"warn_t": warn_t, "warn_price": warn_price, "status": "MOVED",
                    "lead_s": round(times[i] - warn_t, 3), "move_dollars": round(prices[i] - warn_price, 4)}
    return {"warn_t": warn_t, "warn_price": warn_price, "status": "CENSORED",
            "lead_s": None, "move_dollars": None}
