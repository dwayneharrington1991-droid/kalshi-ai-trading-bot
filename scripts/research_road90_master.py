"""MASTER independent forecasting (R90-121). DEVELOPMENT ONLY.

Each (outcome, horizon) forecast is its own record. The module offers no way to average across outcomes or horizons:
combine() refuses, by design, so an aggregate cannot be reported as a single forecast. Probabilities are validated to
[0, 1] and must come from a fitted model (abstain otherwise). The MASTER v1 model is not refit or changed here.
"""
from __future__ import annotations

import math

OUTCOMES = ("reversal_contract_price", "reversal_settlement")  # the two reversal labels kept separate (90155)
HORIZONS = (10, 15)                                          # advance-warning priority horizons (90152)


class MasterRefused(ValueError):
    pass


def forecast_record(outcome: str, horizon_s: int, probability, model_digest) -> dict:
    if outcome not in OUTCOMES:
        raise MasterRefused(f"unknown outcome {outcome!r}")
    if horizon_s not in HORIZONS:
        raise MasterRefused(f"horizon {horizon_s} not in MASTER priority set {HORIZONS}")
    if probability is None:
        return {"outcome": outcome, "horizon_s": horizon_s, "abstain": True, "probability": None,
                "model_digest": model_digest}
    p = float(probability)
    if not math.isfinite(p) or not (0.0 <= p <= 1.0):
        raise MasterRefused("probability outside [0, 1]")
    if model_digest is None:
        raise MasterRefused("a probability requires a model digest")
    return {"outcome": outcome, "horizon_s": horizon_s, "abstain": False, "probability": p,
            "model_digest": model_digest}


def forecast_all(per_key: dict, model_digest) -> list:
    """per_key maps (outcome, horizon_s) to a probability or None. Returns one record per key, never combined."""
    return [forecast_record(o, h, p, model_digest) for (o, h), p in sorted(per_key.items())]


def combine(*_args, **_kwargs):
    raise MasterRefused("MASTER forecasts are never averaged across outcomes or horizons")
