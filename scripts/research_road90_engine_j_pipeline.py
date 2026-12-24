"""Engine J anticipation pipeline (R90-118). DEVELOPMENT ONLY. Features follow the frozen study docs/ROAD90_ENGINE_J_STUDY.md.

exhaustion_60 = |r60(t)| - |r60(t-15 s)|, r60 = external log return over the trailing 60 s.
kalshi_lag_5  = external 5 s log return minus (Kalshi mid change over 5 s) / current mid.
Model: research_road90_onset_model.OnsetModel. Abstains when unfitted or features are incomplete.
"""
from __future__ import annotations

import bisect
import math

import research_road90_engine_interface as EI
import research_road90_onset_model as OM

ENGINE_VERSION = "J-exhaustion-lag-logistic/0 (software; unfitted; study frozen)"
STUDY_DOC = "docs/ROAD90_ENGINE_J_STUDY.md"


def _at_or_before(times, values, t):
    i = bisect.bisect_right(times, t) - 1
    return None if i < 0 else values[i]


def _r60(ext_t, ext_p, t):
    a = _at_or_before(ext_t, ext_p, t)
    b = _at_or_before(ext_t, ext_p, t - 60.0)
    if a is None or b is None or a <= 0 or b <= 0:
        return None
    return math.log(a / b)


def build_features(ext_t, ext_p, kal_t, kal_mid, t):
    r_now = _r60(ext_t, ext_p, t)
    r_prev = _r60(ext_t, ext_p, t - 15.0)
    e0 = _at_or_before(ext_t, ext_p, t)
    e5 = _at_or_before(ext_t, ext_p, t - 5.0)
    k0 = _at_or_before(kal_t, kal_mid, t)
    k5 = _at_or_before(kal_t, kal_mid, t - 5.0)
    if None in (r_now, r_prev, e0, e5, k0, k5) or min(e0, e5) <= 0 or not (0.0 < k0 < 1.0):
        return None
    exhaustion = abs(r_now) - abs(r_prev)
    lag = math.log(e0 / e5) - (k0 - k5) / k0
    return [exhaustion, lag]


class EngineJ:
    def __init__(self, model: OM.OnsetModel | None = None):
        self.model = model

    def emit(self, ticker, decision_t, ext_t, ext_p, kal_t, kal_mid) -> EI.EngineOutput:
        fitted = self.model is not None and self.model.w is not None
        base = dict(engine_id="J", engine_version=ENGINE_VERSION, model_digest=self.model.digest() if fitted else None,
                    market_ticker=ticker, side="yes", decision_t=float(decision_t), emitted_at=float(decision_t),
                    input_receipts={"external_price": float(decision_t), "kalshi_mid": float(decision_t)}, horizon_s=None)
        if not fitted:
            return EI.make(**base, abstain=True, abstain_reason="model_not_fitted")
        feats = build_features(ext_t, ext_p, kal_t, kal_mid, decision_t)
        if feats is None:
            return EI.make(**base, abstain=True, abstain_reason="incomplete_features")
        return EI.make(**base, probability=float(self.model.predict_proba([feats])[0]))
