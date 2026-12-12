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
    # TimesFM 2.5 returns 10 columns per step: column 0 is the MEAN, columns 1..9 are the 0.1..0.9 quantile levels.
    # The mean is not a quantile level and can sit outside the quantile ordering, so it is dropped here.
    quant_levels = np.asarray(quant)[0][:, 1:]
    return {"model": "timesfm", "abstain": False, "abstain_reason": None, "horizon": horizon,
            "median": [float(v) for v in np.asarray(point)[0].tolist()],
            "quantiles": [[float(v) for v in row] for row in quant_levels.tolist()]}


# Chronos-2 (approved 90155 for longer experimental horizons). Verified shapes: 64, 180, 1024 and 1100 steps.
CHRONOS2_MAX_HORIZON = 1024


def forecast_chronos2(pipe, context, horizon: int) -> dict:
    """pipe: a loaded chronos Chronos-2 pipeline (BaseChronosPipeline). Input is a 3-D tensor (series, variates, history)."""
    if horizon < 1 or horizon > CHRONOS2_MAX_HORIZON:
        raise ValueError(f"chronos2 horizon must be 1..{CHRONOS2_MAX_HORIZON}")
    if len(context) < MIN_CONTEXT:
        return {"model": "chronos2", "abstain": True, "abstain_reason": f"context_too_short:{len(context)}<{MIN_CONTEXT}",
                "horizon": horizon}
    if any((not math.isfinite(float(x))) for x in context):
        return {"model": "chronos2", "abstain": True, "abstain_reason": "non_finite_context", "horizon": horizon}
    import torch
    ctx = torch.tensor(list(map(float, context)), dtype=torch.float32).reshape(1, 1, -1)
    q, m = pipe.predict_quantiles(ctx, prediction_length=horizon, quantile_levels=[0.1, 0.5, 0.9])
    qq = q[0] if isinstance(q, (list, tuple)) else q
    return {"model": "chronos2", "abstain": False, "abstain_reason": None, "horizon": horizon,
            "median": [float(v) for v in torch.as_tensor(qq).reshape(horizon, -1)[:, 1].tolist()],  # 0.5 quantile column
            "quantiles": [[float(v) for v in row] for row in torch.as_tensor(qq).reshape(horizon, -1).tolist()]}


# Chronos-Bolt (amazon/chronos-bolt-*): native trained horizon 64 steps (config prediction_length). Beyond it the
# adapter REFUSES, it does not extrapolate (see docs/ROAD90_ENGINE_D_HORIZONS.md).
CHRONOS_BOLT_MAX_HORIZON = 64


def forecast_chronos_bolt(pipe, context, horizon: int) -> dict:
    if horizon < 1 or horizon > CHRONOS_BOLT_MAX_HORIZON:
        raise ValueError(f"chronos-bolt horizon must be 1..{CHRONOS_BOLT_MAX_HORIZON} (native trained length)")
    if len(context) < MIN_CONTEXT:
        return {"model": "chronos_bolt", "abstain": True, "abstain_reason": f"context_too_short:{len(context)}<{MIN_CONTEXT}",
                "horizon": horizon}
    if any((not math.isfinite(float(x))) for x in context):
        return {"model": "chronos_bolt", "abstain": True, "abstain_reason": "non_finite_context", "horizon": horizon}
    import torch
    # Chronos-Bolt takes a 2-D context (batch, time); Chronos-2 takes 3-D (series, variates, time). Verified 90186.
    ctx = torch.tensor(list(map(float, context)), dtype=torch.float32).reshape(1, -1)
    q, m = pipe.predict_quantiles(ctx, prediction_length=horizon, quantile_levels=[0.1, 0.5, 0.9])
    qq = q[0] if isinstance(q, (list, tuple)) else q
    return {"model": "chronos_bolt", "abstain": False, "abstain_reason": None, "horizon": horizon,
            "median": [float(v) for v in torch.as_tensor(qq).reshape(horizon, -1)[:, 1].tolist()],
            "quantiles": [[float(v) for v in row] for row in torch.as_tensor(qq).reshape(horizon, -1).tolist()]}

