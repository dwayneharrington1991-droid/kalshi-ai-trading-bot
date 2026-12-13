"""FLIP V2 target contract (command 90207). Follows docs/ROAD90_FLIP_V2_SPEC.md. RESEARCH ONLY.

A target is produced ONLY by a validated model object passed in with a verified digest. With no model, every
call returns an ABSENT target with a reason. Nothing here invents a price target.
"""
from __future__ import annotations

from dataclasses import dataclass
import math

MIN_EXECUTABLE_C = 0.1
MAX_PRICE_C = 100.0


@dataclass(frozen=True)
class TargetForecast:
    present: bool
    predicted_target_c: float | None
    target_source: str | None
    reason: str | None = None


ABSENT_NO_MODEL = TargetForecast(False, None, None, "no validated target model")


def forecast_target(model, entry_ask_c: float, context: list, horizon_s: int) -> TargetForecast:
    """model: an object with .model_id, .validated (bool) and .predict_target(context, horizon_s) -> float (cents) or None.
    Absent unless the model is validated and returns a finite number. Predictions outside the executable range are refused."""
    if model is None or getattr(model, "validated", False) is not True:
        return ABSENT_NO_MODEL
    out = model.predict_target(context, horizon_s)
    if type(out) not in (float, int) or not math.isfinite(out):
        return TargetForecast(False, None, getattr(model, "model_id", None), "model abstained")
    if type(entry_ask_c) not in (float, int) or not math.isfinite(entry_ask_c) or not 0 < entry_ask_c < MAX_PRICE_C:
        return TargetForecast(False, None, model.model_id, "invalid executable entry")
    target = round(float(out), 3)
    if not MIN_EXECUTABLE_C <= target < MAX_PRICE_C:
        return TargetForecast(False, None, model.model_id, "outside executable range")
    if target <= entry_ask_c:
        return TargetForecast(False, None, model.model_id, "target not above entry (not an appreciation forecast)")
    return TargetForecast(True, target, model.model_id, None)
