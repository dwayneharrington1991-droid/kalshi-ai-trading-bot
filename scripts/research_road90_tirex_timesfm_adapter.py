"""Adapters for TiRex (tirex-ts 1.4.2) and TimesFM 2.5 (timesfm 3.0.2), DEVELOPMENT ONLY, research only.

The adapters take an ALREADY LOADED model (dependency injection), so the portable tests run in the dev venv with fakes.
The real models run only in the isolated forecasting environment (~/.kalshi-research/venv-forecast).

Output is a contract-price FORECAST (median path and quantile band), not a probability. It is NOT an EngineOutput and
must not be labelled as an independent settlement probability.

Horizon limits (from the smoke tests, see docs/ROAD90_FORECAST_ENV.md):
  TiRex 1.4.2: 16 and 64 steps verified; 64 is the highest verified limit here.
  TimesFM 2.5: native horizon 128; 16, 64 and 128 verified.
"""
from __future__ import annotations

import math

LIMITS = {"tirex": 64, "timesfm": 128}
MIN_CONTEXT = 64


def _check(model_name: str, context, horizon: int):
    if model_name not in LIMITS:
        raise ValueError("model_name must be 'tirex' or 'timesfm'")
    if horizon < 1 or horizon > LIMITS[model_name]:
        raise ValueError(f"{model_name} horizon must be 1..{LIMITS[model_name]} (verified limit)")
    if len(context) < MIN_CONTEXT:
        return f"context_too_short:{len(context)}<{MIN_CONTEXT}"
    if any((not math.isfinite(float(x))) for x in context):
        return "non_finite_context"
    return None


def forecast_tirex(model, context, horizon: int) -> dict:
    reason = _check("tirex", context, horizon)
    if reason:
        return {"model": "tirex", "abstain": True, "abstain_reason": reason, "horizon": horizon}
    import torch
    ctx = torch.tensor([list(map(float, context))], dtype=torch.float32)
    q, m = model.forecast(context=ctx, prediction_length=horizon)
    return {"model": "tirex", "abstain": False, "abstain_reason": None, "horizon": horizon,
            "median": [float(v) for v in m[0].tolist()],
            "quantiles": [[float(v) for v in row] for row in q[0].tolist()]}


def forecast_timesfm(model, context, horizon: int) -> dict:
    reason = _check("timesfm", context, horizon)
    if reason:
        return {"model": "timesfm", "abstain": True, "abstain_reason": reason, "horizon": horizon}
    import numpy as np
    point, quant = model.forecast(horizon=horizon, inputs=[np.asarray(context, dtype=np.float32)])
    return {"model": "timesfm", "abstain": False, "abstain_reason": None, "horizon": horizon,
            "median": [float(v) for v in np.asarray(point)[0].tolist()],
            "quantiles": [[float(v) for v in row] for row in np.asarray(quant)[0].tolist()]}
