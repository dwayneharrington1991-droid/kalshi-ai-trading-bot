"""Engine I predictive pipeline (R90-117). DEVELOPMENT ONLY. Software: cross-exchange lead-lag features, model, output.

Features at decision time t (all causal, receipt-time based):
  ext_ret_1s, ext_ret_5s   : log return of the external reference price over 1 s and 5 s
  kal_chg_5s               : change of the Kalshi YES mid over 5 s (dollars)
  lead_gap_5s              : ext_ret_5s minus the Kalshi change expressed as a log-price move at the current mid
Model: research_road90_onset_model.OnsetModel. Abstains when any feature is missing or the model is unfitted.
Fitting on real data is separate and data-dependent (R90-117F, AWAITING DATA).
"""
from __future__ import annotations

import bisect
import math

import research_road90_engine_interface as EI
import research_road90_onset_model as OM

ENGINE_VERSION = "I-leadlag-logistic/0 (software; unfitted on real data)"
FEATURES = ("ext_ret_1s", "ext_ret_5s", "kal_chg_5s", "lead_gap_5s")


def _at_or_before(times, values, t):
    i = bisect.bisect_right(times, t) - 1
    return None if i < 0 else values[i]


def build_features(ext_t, ext_p, kal_t, kal_mid, t):
    e0 = _at_or_before(ext_t, ext_p, t)
    e1 = _at_or_before(ext_t, ext_p, t - 1.0)
    e5 = _at_or_before(ext_t, ext_p, t - 5.0)
    k0 = _at_or_before(kal_t, kal_mid, t)
    k5 = _at_or_before(kal_t, kal_mid, t - 5.0)
    if None in (e0, e1, e5, k0, k5) or min(e0, e1, e5) <= 0 or not (0.0 < k0 < 1.0):
        return None
    ext1 = math.log(e0 / e1)
    ext5 = math.log(e0 / e5)
    kal5 = k0 - k5
    gap = ext5 - kal5 / k0   # Kalshi move expressed as a fraction of its current level
    return [ext1, ext5, kal5, gap]


class EngineI:
    def __init__(self, model: OM.OnsetModel | None = None):
        self.model = model

    def emit(self, ticker, decision_t, ext_t, ext_p, kal_t, kal_mid) -> EI.EngineOutput:
        fitted = self.model is not None and self.model.w is not None
        base = dict(engine_id="I", engine_version=ENGINE_VERSION,
                    model_digest=self.model.digest() if fitted else None, market_ticker=ticker, side="yes",
                    decision_t=float(decision_t), emitted_at=float(decision_t),
                    input_receipts={"external_price": float(decision_t), "kalshi_mid": float(decision_t)}, horizon_s=None)
        if not fitted:
            return EI.make(**base, abstain=True, abstain_reason="model_not_fitted")
        feats = build_features(ext_t, ext_p, kal_t, kal_mid, decision_t)
        if feats is None:
            return EI.make(**base, abstain=True, abstain_reason="incomplete_features")
        return EI.make(**base, probability=float(self.model.predict_proba([feats])[0]))
