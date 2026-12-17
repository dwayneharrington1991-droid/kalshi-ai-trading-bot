"""Research-only response of an official averaging scenario to a spot move."""
from __future__ import annotations

from dataclasses import replace
import math
from numbers import Real

from research_road94_collective_receipts import value_scenario


def sensitivity(rule, *, decision, reference, average_ticks, sigma, forecast, artifact_sha,
                yes_bid, yes_ask, no_bid, no_ask, shock_bps=5.):
    """Return model slopes and quote gaps without inferring an executable opportunity."""
    quotes = {"UP": (yes_bid, yes_ask), "DOWN": (no_bid, no_ask)}
    prices = (*quotes["UP"], *quotes["DOWN"], shock_bps)
    if (not all(isinstance(x, Real) and not isinstance(x, bool) and math.isfinite(x) for x in prices)
            or not all(0 < bid <= ask < 1 for bid, ask in quotes.values()) or not 0 < shock_bps <= 50):
        raise ValueError("invalid bounded price quotes or scenario shock")
    ticks = tuple(average_ticks)
    inputs = dict(decision=decision, reference=reference, average_ticks=ticks, sigma=sigma,
                  artifact_sha=artifact_sha)
    middle = value_scenario(rule, forecast=forecast, **inputs)
    if middle["p_up"] is None:
        return {"status": middle["status"], "side_stats": {}}
    weaker = value_scenario(rule, forecast=replace(
        forecast, estimated_move_bps=forecast.estimated_move_bps - shock_bps), **inputs)
    stronger = value_scenario(rule, forecast=replace(
        forecast, estimated_move_bps=forecast.estimated_move_bps + shock_bps), **inputs)
    output = {}
    for side, (bid, ask) in quotes.items():
        level, down, up, zero = (middle["p_up"], weaker["p_up"], stronger["p_up"], middle["zero_drift_p_up"])
        if side == "DOWN":
            level, down, up, zero = (1 - p for p in (level, down, up, zero))
        output[side] = {
            "current_displayed_bid_fraction": bid, "current_displayed_ask_fraction": ask,
            "model_price_fraction": level, "zero_move_model_price_fraction": zero,
            "model_minus_ask_fraction": level - ask, "lower_shock_price_fraction": down,
            "upper_shock_price_fraction": up,
            "price_sensitivity_per_btc_bp": (up - down) / (2 * shock_bps),
        }
    return {"status": "ASSUMPTION_SENSITIVITY_ONLY", "side_stats": output}
