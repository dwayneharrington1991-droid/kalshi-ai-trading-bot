"""Contract-price forecast record (R90-210). DEVELOPMENT ONLY, research only.

Wraps an adapter output (TiRex / TimesFM / Chronos-2 median and quantile path, see
research_road90_tirex_timesfm_adapter.py) as a CONTRACT-PRICE forecast. It is NOT an EngineOutput and it carries no
"probability" field, because a price path is not a settlement probability.

Native horizon handling: the requested horizon in seconds is converted to model steps using the cadence the caller
states. If the steps exceed the model's native limit, the record abstains with reason horizon_over_native_limit.
Nothing is chunked or extrapolated. Every value must lie in [0, 1] dollars and quantiles must be non-decreasing.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_tirex_timesfm_adapter as TA  # noqa: E402

KIND = "CONTRACT_PRICE_FORECAST"
LABEL = "research contract-price forecast, not a probability"


class PriceForecastRefused(ValueError):
    pass


def _in_unit(x: float) -> bool:
    return math.isfinite(x) and 0.0 <= x <= 1.0


def to_record(adapter_out: dict, *, market_ticker: str, side: str, decision_t: float, horizon_s: float,
              step_s: float, model_digest: str | None) -> dict:
    if side not in ("yes", "no"):
        raise PriceForecastRefused("side must be yes or no")
    if not all(type(v) in (int, float) and math.isfinite(v) for v in (decision_t, horizon_s, step_s)):
        raise PriceForecastRefused("forecast clocks must be finite")
    if horizon_s <= 0 or step_s <= 0:
        raise PriceForecastRefused("horizon and step must be positive")
    model = adapter_out.get("model")
    if model not in TA.LIMITS and model not in ("chronos2", "chronos_bolt"):
        raise PriceForecastRefused(f"unknown model {model!r}")
    native_steps = horizon_s / step_s
    if not math.isfinite(native_steps):
        raise PriceForecastRefused("unsupported horizon-to-cadence ratio")
    steps = round(native_steps)
    if model == "chronos2":
        limit = TA.CHRONOS2_MAX_HORIZON
    elif model == "chronos_bolt":
        limit = TA.CHRONOS_BOLT_MAX_HORIZON
    else:
        limit = TA.LIMITS[model]
    base = {"kind": KIND, "label": LABEL, "research_only": True, "alert": False, "order": False,
            "model": model, "market_ticker": market_ticker, "side": side, "decision_t": decision_t,
            "horizon_s": horizon_s, "steps": steps, "step_s": step_s, "model_digest": model_digest}
    if steps < 1 or not math.isclose(native_steps, steps, abs_tol=1e-9, rel_tol=0.):
        return {**base, "steps": None, "abstain": True, "abstain_reason": "horizon_not_aligned_to_cadence",
                "median": None, "quantiles": None}
    if adapter_out.get("abstain"):
        return {**base, "abstain": True, "abstain_reason": adapter_out.get("abstain_reason"), "median": None,
                "quantiles": None}
    if steps > limit:
        return {**base, "abstain": True, "abstain_reason": "horizon_over_native_limit", "median": None,
                "quantiles": None}
    median = adapter_out["median"]
    quantiles = adapter_out["quantiles"]
    if len(median) < steps:
        raise PriceForecastRefused("adapter returned fewer steps than the requested horizon")
    median = median[:steps]
    # adapter layout: quantiles[step][level] (one row per forecast step, quantile levels inside the row)
    quantiles = quantiles[:steps]
    if len(quantiles) < steps:
        raise PriceForecastRefused("adapter returned fewer quantile rows than the requested steps")
    if not all(_in_unit(x) for x in median) or not all(_in_unit(x) for row in quantiles for x in row):
        raise PriceForecastRefused("contract price outside [0, 1] dollars")
    # within each step the quantile levels must not cross
    for row in quantiles:
        if any(row[i] > row[i + 1] for i in range(len(row) - 1)):
            raise PriceForecastRefused("quantile levels cross at some step")
    return {**base, "abstain": False, "abstain_reason": None, "median": median, "quantiles": quantiles}
