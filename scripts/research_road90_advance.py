"""10-15 s advance reversal forecasting (R90-125). DEVELOPMENT ONLY.

Software wiring: the separate onset model (research_road90_onset_model) for horizons 10 s and 15 s, fitted on a
chronological TRAIN split, scored on a later HOLD-OUT split. evaluate_advance() refuses to score unless it is given
eligible held-out data with at least MIN_N examples per horizon; otherwise it reports awaiting_data and computes nothing.
No accuracy, Brier or skill number is produced without that data.
"""
from __future__ import annotations

import research_road90_onset_model as OM

HORIZONS = (10, 15)
MIN_N = 100


def evaluate_advance(holdout_eligible: bool, holdout_by_horizon: dict | None, model: OM.OnsetModel | None) -> dict:
    if not holdout_eligible or not holdout_by_horizon:
        return {"status": "awaiting_data", "reason": "no eligible held-out data; nothing scored", "scores": None}
    if model is None or model.w is None:
        return {"status": "refused", "reason": "model_not_fitted", "scores": None}
    scores = {}
    for h in HORIZONS:
        X, y = holdout_by_horizon.get(h, (None, None))
        if X is None or len(y) < MIN_N:
            scores[h] = {"status": "insufficient", "n": 0 if y is None else len(y)}
            continue
        p = model.predict_proba(X)
        scores[h] = {"status": "ok", "n": int(len(y)), "brier": OM.brier(p, y)}
    return {"status": "scored", "scores": scores, "claim": "held-out score only; not a validated predictive edge"}
