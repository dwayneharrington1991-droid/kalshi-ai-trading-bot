"""Engine E adapter: the frozen SCALP2-P target-hit logistic models emitted as EngineOutput (research only).

The live scanner's 2–5 minute forecast is the SCALP2-P predictor (smart_scalp_service.tp_predict). Its model file is
pinned by digest in the service (TP_MODEL_SHA); this adapter pins the same digest and refuses any other file.
Horizons 120 s and 240 s fall in the 2–5 minute band; 30 s and 60 s are also in the file.

Scoring is the service's transform: standardize with mu/sd, missing -> 0 plus a missing indicator, intercept,
logistic. The output is a probability of target hit, not a call. Coverage matters: the model expects the full
28-feature vector from live state; a partial vector is scored with the missing indicators and must be reported as
partial coverage by the caller.
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_engine_interface as I  # noqa: E402

MODEL = HERE.parent / "research_artifacts" / "scalp2" / "logistic_target_hit.json"
MODEL_SHA256 = "89b70a769112219d1b3094533de1145422900ab2567ba40fa72aefdb2bee8b0e"  # = smart_scalp_service.TP_MODEL_SHA
VERSION = "scalp2p-target-hit-frozen"
HORIZONS = ("30", "60", "120", "240")
BAND_HORIZONS = ("120", "240")  # 2–5 minute band


def load_model(path: Path = MODEL) -> dict:
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != MODEL_SHA256:
        raise I.InterfaceError("SCALP2-P model digest does not match the pinned service digest")
    return json.loads(raw)


def predict(model: dict, horizon: str, features: dict) -> float:
    m = model["models"][horizon]
    names = m["features"]
    n = len(names)
    z = m["intercept"]
    for i, name in enumerate(names):
        v = features.get(name)
        miss = v is None or (isinstance(v, float) and not math.isfinite(v))
        z += m["coef"][i] * ((0.0 if miss else float(v)) - m["mu"][i]) / m["sd"][i]
        z += m["coef"][n + i] * (1.0 if miss else 0.0)
    return 1.0 / (1.0 + math.exp(-max(-35.0, min(35.0, z))))


def emit(model: dict, horizon: str, features: dict, market_ticker: str, side: str, decision_t: float,
         emitted_at: float, newest_input_t: float) -> I.EngineOutput:
    common = dict(engine_id="E", engine_version=f"{VERSION}/h{horizon}", model_digest=MODEL_SHA256,
                  market_ticker=market_ticker, side=side, decision_t=decision_t, emitted_at=emitted_at,
                  input_receipts={"live_state": newest_input_t}, horizon_s=int(horizon))
    names = model["models"][horizon]["features"]
    if all(features.get(f) is None for f in names):
        return I.make(**common, probability=None, abstain=True, abstain_reason="all_features_missing")
    return I.make(**common, probability=predict(model, horizon, features))
