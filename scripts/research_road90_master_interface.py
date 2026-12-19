"""MASTER matched-target forecast interface (R90-207). DEVELOPMENT ONLY.

One entry point that turns engine outputs into a MASTER forecast for ONE outcome and ONE horizon at ONE decision time.

Rules (in addition to the combiner's own causal, matched and staleness checks):
  - No registered weights -> abstain with reason "no_fitted_weights". Weights are never invented or defaulted.
  - Weights must be registered with fitted_on_end_t <= scored_start_t, so the scored period cannot have been used to fit.
  - Every engine output must target the requested horizon, and its outcome binding must match the requested outcome.
    A different outcome or horizon is refused, never averaged.
  - The result is an EngineOutput with engine_id "MASTER". It is research output only: no alert, no order, no
    predictive claim.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_engine_interface as I  # noqa: E402
import research_road90_master_combiner as C  # noqa: E402


class RegistrationError(ValueError):
    pass


def check_registration(reg: dict | None, scored_start_t: float) -> None:
    """Refuse weights fitted on data that overlaps the scored period. reg=None is allowed; the caller abstains."""
    if reg is None:
        return
    for key in ("weights", "outcome_bindings", "fitted_on_end_t"):
        if key not in reg:
            raise RegistrationError(f"registration missing {key}")
    if not isinstance(reg["fitted_on_end_t"], (int, float)) or reg["fitted_on_end_t"] > scored_start_t:
        raise RegistrationError("weights were fitted on data that overlaps the scored period")


def forecast(outputs: list, *, decision_t: float, emitted_at: float, outcome: str, horizon_s: int,
             registration: dict | None, scored_start_t: float) -> I.EngineOutput:
    check_registration(registration, scored_start_t)
    if registration is None:
        digest = C.params_digest({}, {})
        return I.make(engine_id="MASTER", engine_version=C.VERSION, model_digest=digest,
                      market_ticker=outputs[0].market_ticker if outputs else "NONE",
                      side=outputs[0].side if outputs else "yes", decision_t=decision_t, emitted_at=emitted_at,
                      input_receipts={}, horizon_s=horizon_s, probability=None, abstain=True,
                      abstain_reason="no_fitted_weights")
    for o in outputs:
        if o.horizon_s != horizon_s:
            raise I.InterfaceError(f"engine {o.engine_id} targets horizon {o.horizon_s}, requested {horizon_s}")
    bindings = registration["outcome_bindings"]
    for o in outputs:
        b = bindings.get(o.engine_id)
        if b is not None and b[2] != outcome:
            raise I.InterfaceError(f"engine {o.engine_id} is bound to outcome {b[2]!r}, requested {outcome!r}")
    return C.combine(outputs, decision_t, registration["weights"], emitted_at,
                     outcome_bindings=bindings)
