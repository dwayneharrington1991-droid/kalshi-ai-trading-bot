"""Immediate emission path (DEVELOPMENT ONLY; research only; mock transport in tests).

on_detection() is called by the detector at the moment it fires. It builds one unified FLIP WARNING record and sends it
through the research delivery pipeline IN THAT SAME CALL. Nothing here waits for a scheduled scan, a candle close, a
scalp call or a position; the module imports none of those and has no scheduler, timer or queue.
Refuses (no send) when the detector did not fire or any schema field is missing or invalid.
"""
from __future__ import annotations

import research_road90_delivery as DL  # noqa: F401  (pipeline and routing rules)
import research_road90_flip_schema as FS

# Detectors report UP/DOWN (UP = YES ask, DOWN = NO ask); the FLIP schema takes YES/NO.
_SIDE_MAP = {"UP": "YES", "DOWN": "NO"}


def on_detection(detection: dict, context: dict, pipeline) -> dict:
    """detection: result of research_road90_reversal_detector.detect(); context: market_ticker, side, decision_t,
    current_price, executable_size, reversal_condition. Sends at once and returns the pipeline's result."""
    if not detection.get("fired"):
        return {"status": "not_fired", "sent": False}
    try:
        flip = FS.build({"side": _SIDE_MAP.get(context.get("side"), context.get("side")), "current_price": context.get("current_price"),
                         "executable_size": context.get("executable_size"), "window_s": detection.get("window_s"),
                         "reversal_condition": context.get("reversal_condition")})
    except FS.SchemaError as exc:
        return {"status": "refused", "reason": str(exc), "sent": False}
    rec = {"kind": "FLIP_WARNING", "market_ticker": context.get("market_ticker"), "side": flip["side"],
           "decision_t": context.get("decision_t"), "horizon_s": flip["window_s"], "probability": None,
           "research_only": True, "alert": False, "order": False}
    if not rec["market_ticker"] or rec["decision_t"] is None:
        return {"status": "refused", "reason": "missing market_ticker or decision_t", "sent": False}
    result = pipeline.deliver({**rec, "flip": flip})
    result["sent"] = result.get("status") == "sent"
    result["text"] = FS.format_text(flip)
    return result
