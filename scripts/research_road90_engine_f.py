"""Engine F adapter (DEVELOPMENT ONLY). Features come from research_road90_regime; NO forecast rule is registered.

Until an owner-registered rule exists, every output abstains with reason 'no_registered_forecast_rule'.
The interface forbids a probability without a rule, so none is emitted.
"""
from __future__ import annotations

import research_road90_engine_interface as EI

ENGINE_VERSION = "F-regime-features/0 (no forecast rule registered)"


def emit(ticker: str, decision_t: float, features: dict, emitted_at: float | None = None) -> EI.EngineOutput:
    emitted = decision_t if emitted_at is None else float(emitted_at)
    return EI.make(engine_id="F", engine_version=ENGINE_VERSION, model_digest=None, market_ticker=ticker,
                   side="yes", decision_t=float(decision_t), emitted_at=emitted,
                   input_receipts={"reference_price": float(decision_t)}, horizon_s=None,
                   abstain=True, abstain_reason="no_registered_forecast_rule")
