"""Engine H: final-settlement rule at minute 10 with the Kalshi-mid rule (DEVELOPMENT ONLY; rule, no fitted model).

Definition (from docs/ENGINE_INVENTORY.md): the forecast is the Kalshi YES mid observed at minute 10 of the market.
It is scored against the OFFICIAL settlement outcome (final5.outcome in the Oracle scalp database; exported once).
No model is fitted, so model_digest is None. The output abstains when the mid is missing or the snapshot is outside
the minute-10 window. It is a market quote, not a predictive model with an edge.
"""
from __future__ import annotations

import research_road90_engine_interface as EI

ENGINE_VERSION = "H-kalshi-mid-minute10/1"
MINUTE10_MIN_S = 600.0
MINUTE10_MAX_S = 660.0


def emit(row: dict, emitted_at: float | None = None) -> EI.EngineOutput:
    """row: ticker, ts (decision time), p_up_kalshi (Kalshi YES mid), minute_s (seconds since market open)."""
    decision_t = float(row["ts"])
    emitted = decision_t if emitted_at is None else float(emitted_at)
    base = dict(engine_id="H", engine_version=ENGINE_VERSION, model_digest=None, market_ticker=row["ticker"],
                side="yes", decision_t=decision_t, emitted_at=emitted,
                input_receipts={"kalshi_mid": decision_t}, horizon_s=None)
    minute = row.get("minute_s")
    if minute is None or not (MINUTE10_MIN_S <= float(minute) <= MINUTE10_MAX_S):
        return EI.make(**base, abstain=True, abstain_reason="outside_minute_10_window")
    mid = row.get("p_up_kalshi")
    if mid is None:
        return EI.make(**base, abstain=True, abstain_reason="no_kalshi_mid")
    return EI.make(**base, probability=float(mid))
