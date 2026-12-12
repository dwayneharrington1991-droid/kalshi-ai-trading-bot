"""Engine K developing-move adapter (R90-120), development only.

Reports whether the developing baseline fired and the market state at that time. It emits a rule flag.
"""
from __future__ import annotations

import research_road90_anticipation as A


def emit_k(samples: dict, t: float, close_t: float, horizon_s: int, side: str) -> dict:
    res = A.detect_horizon(samples, t, close_t, horizon_s, side)
    return {
        "engine_id": "K",
        "horizon_s": horizon_s,
        "side": side,
        "decision_t": float(t),
        "fired": bool(res["fired"]),
        "class": res.get("class"),
        "split_status": res.get("split_status"),
        "probability": None,            # deliberately none: rule-based, not a probability
        "output_type": "rule_fire_flag",
    }
