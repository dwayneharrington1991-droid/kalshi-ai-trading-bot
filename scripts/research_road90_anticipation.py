"""Command 90145 developing-reversal baseline at 5–120 s to close.

Rule per horizon h (same as research_road90_reversal_detector, with the window extended to every horizon):
  1. 0 < seconds_to_close <= h
  2. executable ask(t) - executable ask(t - 15 s) >= 0.02 (absolute move; no price term)
  3. size at the executable ask >= 10 contracts, observed at t
  4. both samples exist (no history, no trigger)

A firing already requires a +2¢ move. The price split describes the developing move's market state.
"""
from __future__ import annotations

import research_road90_reversal_detector as RD

HORIZONS = (5, 10, 15, 20, 30, 45, 60, 120)
SPLIT_LEVEL = 0.50


def detect_horizon(samples: dict, t: float, close_t: float, horizon_s: int, side: str) -> dict:
    if horizon_s not in HORIZONS:
        raise ValueError(f"horizon_s must be one of {HORIZONS}")
    res = RD.developing(samples, t, close_t, horizon_s, side)
    res["horizon_s"] = horizon_s
    res["class"] = None
    if res["fired"]:
        now = RD._at_or_before(samples["times"], samples["ask"], t)[1]
        res["class"] = "developing_underdog" if now < SPLIT_LEVEL else "developing_favorite"
        res["split_status"] = "DEVELOPING_MOVE_OBSERVED"
    return res
