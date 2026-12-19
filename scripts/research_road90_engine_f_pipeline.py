"""Engine F predictive pipeline (R90-116). DEVELOPMENT ONLY. Software: features, model definition, output.

Features (causal, from one reference price series): regime features from research_road90_regime (range position,
momentum 60 s and 300 s, realized volatility 60 s, momentum x volatility 60 s). Model: the logistic model in
research_road90_onset_model.OnsetModel. Output: an EngineOutput with a probability only when a model has been fitted
and features are complete; otherwise an abstention with a reason. Fitting on real data is a separate data-dependent item
(AWAITING DATA) and is NOT run here.
"""
from __future__ import annotations

import research_road90_engine_interface as EI
import research_road90_onset_model as OM
import research_road90_regime as R

ENGINE_VERSION = "F-regime-logistic/0 (software; unfitted on real data)"
FEATURES = ("range_position_60", "momentum_60", "momentum_300", "realized_vol_60", "momentum_x_vol_60")


def build_features(times, prices, t):
    rp = R.range_position(times, prices, t, 60)
    m60 = R.momentum(times, prices, t, 60)
    m300 = R.momentum(times, prices, t, 300)
    v60 = R.realized_vol(times, prices, t, 60)
    mv = R.momentum_x_vol(times, prices, t, 60)
    vals = [rp, m60, m300, v60, mv]
    if any(v is None for v in vals):
        return None
    return vals


class EngineF:
    def __init__(self, model: OM.OnsetModel | None = None):
        self.model = model

    def emit(self, ticker: str, decision_t: float, times, prices) -> EI.EngineOutput:
        base = dict(engine_id="F", engine_version=ENGINE_VERSION,
                    model_digest=self.model.digest() if self.model is not None and self.model.w is not None else None,
                    market_ticker=ticker, side="yes", decision_t=float(decision_t), emitted_at=float(decision_t),
                    input_receipts={"reference_price": float(decision_t)}, horizon_s=None)
        if self.model is None or self.model.w is None:
            return EI.make(**base, abstain=True, abstain_reason="model_not_fitted")
        feats = build_features(times, prices, decision_t)
        if feats is None:
            return EI.make(**base, abstain=True, abstain_reason="incomplete_features")
        p = float(self.model.predict_proba([feats])[0])
        return EI.make(**base, probability=p)
