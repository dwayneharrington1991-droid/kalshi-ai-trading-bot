"""Engine K anticipatory adapter (R90-120). DEVELOPMENT ONLY. Wraps the anticipation rule; it is NOT a probability model.

Engine K reports whether the causal anticipation rule fired at a horizon, with the anticipated/confirmed class. The
class split at 0.50 is PROPOSED, NOT CONFIRMED. No probability is produced, because the rule has none, and inventing
one (for example 1.0 when fired) would be a fabricated prediction. The interface's EngineOutput is therefore not used.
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
