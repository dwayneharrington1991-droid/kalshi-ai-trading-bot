"""Shadow contract-price forecasts (R90-210 integration). DEVELOPMENT ONLY, research only.

For each tick: take the causal snapshot up to the decision time, resample the book mid onto a fixed grid (last known mid
at or before each grid time; never a later one), pass the context to a forecasting adapter, and convert the result to a
CONTRACT_PRICE_FORECAST record. Forecast functions are injected, so tests run without model weights.
The grid is 1 s by default. Context shorter than the adapter minimum abstains inside the adapter, not here.
"""
from __future__ import annotations

import bisect
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_inference_runner as INR  # noqa: E402
import research_road90_tensor as TN  # noqa: E402
import research_road90_price_forecast as PF  # noqa: E402


def mid_context(states, decision_t: float, length: int, step_s: float = 1.0):
    """Causal mid series on a grid ending at decision_t. Returns (values, grid_times); values may be shorter than
    length when the book has no valid mid early enough, in which case the caller's adapter abstains."""
    times = [t for t, _ in states]
    mids = [TN.mid_of(lv) for _, lv in states]
    grid = [decision_t - (length - 1 - k) * step_s for k in range(length)]
    values, used = [], []
    for g in grid:
        i = bisect.bisect_right(times, g) - 1
        if i < 0 or mids[i] is None:
            continue
        values.append(float(mids[i]))
        used.append(g)
    assert all(u <= decision_t for u in used), "lookahead"
    return values, used


def make_tick_fn(paths, ticker: str, forecast_fn, *, horizon_s: float, step_s: float = 1.0, length: int = 128,
                 side: str = "yes", model_digest: str | None = None, snapshot_fn=INR.snapshot):
    paths = list(paths)

    def fn(tick: dict) -> dict:
        t = float(tick["t"])
        states, _ = snapshot_fn(paths, ticker, t)
        values, _ = mid_context(states, t, length, step_s)
        adapter_out = forecast_fn(values, horizon_s / step_s)
        return PF.to_record(adapter_out, market_ticker=ticker, side=side, decision_t=t, horizon_s=horizon_s,
                            step_s=step_s, model_digest=model_digest)

    return fn
