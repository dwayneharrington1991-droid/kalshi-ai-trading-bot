"""Engine A adapter: the frozen XEX-CHART2 logistic model emitted as EngineOutput (research only).

Scoring matches research_xex: z = ((x - mu) / sd) . w + b, p = sigmoid(z), where x is the five CHART2 features
(missing values set to 0) followed by five missing-flags. The model file's SHA-256 is verified before use, so the
emitted model_digest identifies the exact coefficients. The frozen study's BUY threshold (p >= 0.70) is NOT applied
here; the output is a probability for the interface, never a call. The model JSON's own `call_threshold` field
(0.1156) differs from the frozen study's 0.70; that discrepancy is recorded, not resolved here.

The real-window validation needs the Coinbase per-second database (orderbook_research.sqlite3), which is not on this
machine; it is not read or copied by this module.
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
import scalp_chart2 as C  # noqa: E402

MODEL = HERE.parent / "research_artifacts" / "hznp" / "xex_chart2_model.json"
MODEL_SHA256 = "c8697af297e9651085f5accb52ea93bf6ea4ef1dadd2c133be0b27c567319dff"
VERSION = "xex-chart2-frozen-2026-12-02"
HORIZON_S = 300


def load_model(path: Path = MODEL) -> dict:
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != MODEL_SHA256:
        raise I.InterfaceError(f"model digest {digest} does not match the frozen digest")
    m = json.loads(raw)
    if m["features"] != list(C.FEATURES):
        raise I.InterfaceError("model features do not match scalp_chart2.FEATURES")
    n = len(m["features"]) * 2
    if not (len(m["mu"]) == len(m["sd"]) == len(m["w"]) == n):
        raise I.InterfaceError("model vectors must have 10 entries (5 features + 5 missing flags)")
    return m


def score(model: dict, features: dict) -> float:
    xs, flags = [], []
    for name in model["features"]:
        v = features.get(name)
        xs.append(0.0 if v is None else float(v))
        flags.append(0.0 if v is not None else 1.0)
    x = xs + flags
    z = sum(((xi - mi) / si) * wi for xi, mi, si, wi in zip(x, model["mu"], model["sd"], model["w"])) + model["b"]
    return 1.0 / (1.0 + math.exp(-z))


def emit(model: dict, features: dict, market_ticker: str, side: str, decision_t: float,
         emitted_at: float, input_receipt: float) -> I.EngineOutput:
    if all(features.get(f) is None for f in model["features"]):
        return I.make(engine_id="A", engine_version=VERSION, model_digest=MODEL_SHA256, market_ticker=market_ticker,
                      side=side, decision_t=decision_t, emitted_at=emitted_at,
                      input_receipts={"coinbase_per_second": input_receipt}, horizon_s=HORIZON_S,
                      probability=None, abstain=True, abstain_reason="all_features_missing")
    p = score(model, features)
    return I.make(engine_id="A", engine_version=VERSION, model_digest=MODEL_SHA256, market_ticker=market_ticker,
                  side=side, decision_t=decision_t, emitted_at=emitted_at,
                  input_receipts={"coinbase_per_second": input_receipt}, horizon_s=HORIZON_S, probability=p)
