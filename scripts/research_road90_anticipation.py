"""Command 90145: anticipatory reversal detection at 5, 10, 15, 20, 30, 45, 60 and 120 s warning horizons
(DEVELOPMENT ONLY; fixed causal rule; NOT evaluated).

Rule per horizon h (same as research_road90_reversal_detector, with the window extended to every horizon):
  1. 0 < seconds_to_close <= h
  2. executable ask(t) - executable ask(t - 15 s) >= 0.02 (absolute move; no price term)
  3. size at the executable ask >= 10 contracts, observed at t
  4. both samples exist (no history, no trigger)

SPLIT (PROPOSED, NOT CONFIRMED; the label is not registered): a firing is ANTICIPATED if the side's executable ask at
decision time is below 0.50 (the side is not yet the favourite), and CONFIRMED if it is at or above 0.50.
This split is a definition only; no outcome is read, and no accuracy or profit claim follows from it.
"""
from __future__ import annotations

import research_road90_reversal_detector as RD

HORIZONS = (5, 10, 15, 20, 30, 45, 60, 120)
SPLIT_LEVEL = 0.50


def detect_horizon(samples: dict, t: float, close_t: float, horizon_s: int, side: str) -> dict:
    if horizon_s not in HORIZONS:
        raise ValueError(f"horizon_s must be one of {HORIZONS}")
    # Reuse the causal rule; its window check is relaxed to this horizon by passing the horizon as the window.
    saved = RD.ALLOWED_WINDOWS
    RD.ALLOWED_WINDOWS = tuple(HORIZONS)
    try:
        res = RD.detect(samples, t, close_t, horizon_s, side)
    finally:
        RD.ALLOWED_WINDOWS = saved
    res["horizon_s"] = horizon_s
    res["class"] = None
    if res["fired"]:
        now = RD._at_or_before(samples["times"], samples["ask"], t)[1]
        res["class"] = "anticipated" if now < SPLIT_LEVEL else "confirmed"
        res["split_status"] = "PROPOSED, NOT CONFIRMED"
    return res
