"""Engine B adapter: the frozen TOXICITY logistic model emitted as EngineOutput (research only).

Inputs are the four signed VPIN features from executed Coinbase/Kraken BTC volume (cb_vpin60, cb_vpin300, kr_vpin60,
kr_vpin300; None when missing) and the receipt time of the newest collector row used. Scoring matches research_xex:
z = ((x - mu) / sd) . w + b with four missing-flags appended, p = sigmoid(z).

Staleness: if the newest flow row is older than the export's own MAX_ROW_AGE_S before the decision, the output abstains
with reason stale_flow_inputs. That constant is imported from export_orderflow_records, not copied.

Digest: the frozen study document does NOT record a digest for xex_tox_model.json. MODEL_SHA256 below is the production pin
(LF-normalized); it equals scalp_opportunity.MODEL_SHA. The frozen study does not record a digest.
The model's call_threshold field is not used; the output is a probability, never a call. The real-data validation
needs orderbook_research.sqlite3 on Oracle and is not run here.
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
import export_orderflow_records as X  # noqa: E402  (source of MAX_ROW_AGE_S)

MODEL = HERE.parent / "research_artifacts" / "hznp" / "xex_tox_model.json"
MODEL_SHA256 = "02df9a18552e58034861bd98f2f6b1a927bc04f41f16fc872ddb1e5e330630fd"  # = scalp_opportunity.MODEL_SHA (LF-normalized)
FEATURES = ("cb_vpin300", "kr_vpin300", "cb_vpin60", "kr_vpin60")
VERSION = "xex-tox-frozen-2026-12-02"
HORIZON_S = 300


def file_digest(path: Path) -> str:
    """SHA-256 of the LF-normalized bytes: the production pins are computed this way (checkouts may use CRLF)."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def load_model(path: Path = MODEL) -> dict:
    raw = path.read_bytes()
    if file_digest(path) != MODEL_SHA256:
        raise I.InterfaceError("toxicity model digest does not match the pinned digest")
    m = json.loads(raw)
    if m["features"] != list(FEATURES):
        raise I.InterfaceError("toxicity model features do not match the engine B feature order")
    if not (len(m["mu"]) == len(m["sd"]) == len(m["w"]) == 2 * len(FEATURES)):
        raise I.InterfaceError("toxicity model vectors must have 8 entries (4 features + 4 missing flags)")
    return m


def score(model: dict, features: dict) -> float:
    xs = [0.0 if features.get(f) is None else float(features[f]) for f in FEATURES]
    flags = [1.0 if features.get(f) is None else 0.0 for f in FEATURES]
    x = xs + flags
    z = sum(((xi - mi) / si) * wi for xi, mi, si, wi in zip(x, model["mu"], model["sd"], model["w"])) + model["b"]
    return 1.0 / (1.0 + math.exp(-z))


def emit(model: dict, features: dict, market_ticker: str, side: str, decision_t: float, emitted_at: float,
         newest_flow_row_t: float) -> I.EngineOutput:
    receipts = {"newest_flow_row": newest_flow_row_t}
    age = decision_t - newest_flow_row_t
    if age > X.MAX_ROW_AGE_S:
        return I.make(engine_id="B", engine_version=VERSION, model_digest=MODEL_SHA256, market_ticker=market_ticker,
                      side=side, decision_t=decision_t, emitted_at=emitted_at, input_receipts=receipts,
                      horizon_s=HORIZON_S, probability=None, abstain=True, abstain_reason="stale_flow_inputs")
    if all(features.get(f) is None for f in FEATURES):
        return I.make(engine_id="B", engine_version=VERSION, model_digest=MODEL_SHA256, market_ticker=market_ticker,
                      side=side, decision_t=decision_t, emitted_at=emitted_at, input_receipts=receipts,
                      horizon_s=HORIZON_S, probability=None, abstain=True, abstain_reason="all_flow_features_missing")
    return I.make(engine_id="B", engine_version=VERSION, model_digest=MODEL_SHA256, market_ticker=market_ticker,
                  side=side, decision_t=decision_t, emitted_at=emitted_at, input_receipts=receipts,
                  horizon_s=HORIZON_S, probability=score(model, features))
