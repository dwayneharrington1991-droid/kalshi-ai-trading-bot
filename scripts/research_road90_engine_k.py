"""Engine K adapter: FLIP-K2 logistic model as a frozen, digest-verified EngineOutput (research only).

research_flip_k2.fit returns only a closure, so its parameters are never saved. This adapter re-implements the same
arithmetic (standardize, L2 logistic by gradient descent) and returns the parameters, which can be frozen with a SHA-256
digest over their canonical JSON. Tests check that this fit reproduces the module's fit exactly on the same data.

Features (checkpoint T = close - tau, all observed at or before T): logit(Kalshi trailing mid), logit(FLIP-G p_flip),
tau/120, and the Coinbase/Kraken one-sided executed share over the last 30 s toward the trailing side.
A row with any feature missing abstains (missing_feature): the module's flow feature can be None.

The repository's flip_k2_dev.json is a RESULTS report with no coefficients, so it is NOT a frozen model; no frozen K2
model exists yet. The real-market run needs the FLIP1-style rows and the last-two-minute quotes database.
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

FEATURES = ("logit_kalshi_trailing", "logit_flipg", "tau_over_120", "flow_toward_trailing_30s")
HORIZON_S = 120
VERSION = "flip-k2-frozen-logistic/1"


def fit_params(X, y, l2=1.0, iters=800, lr=0.3) -> dict:
    n, k = len(X), len(X[0])
    mu = [sum(r[j] for r in X) / n for j in range(k)]
    sd = [max(1e-9, (sum((r[j] - mu[j]) ** 2 for r in X) / n) ** 0.5) for j in range(k)]
    Z = [[(r[j] - mu[j]) / sd[j] for j in range(k)] for r in X]
    w, b = [0.0] * k, 0.0
    for _ in range(iters):
        g, gb = [0.0] * k, 0.0
        for z, t in zip(Z, y):
            p = 1 / (1 + math.exp(-max(-35, min(35, b + sum(a * c for a, c in zip(w, z))))))
            for j in range(k):
                g[j] += (p - t) * z[j]
            gb += p - t
        w = [w[j] - lr * (g[j] / n + l2 * w[j] / n) for j in range(k)]
        b -= lr * gb / n
    return {"features": list(FEATURES), "mu": mu, "sd": sd, "w": w, "b": b}


def predict(params: dict, row) -> float:
    z = params["b"] + sum(a * (row[j] - params["mu"][j]) / params["sd"][j] for j, a in enumerate(params["w"]))
    return 1 / (1 + math.exp(-max(-35, min(35, z))))


def digest(params: dict) -> str:
    return hashlib.sha256(json.dumps(params, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def save_frozen(params: dict, path: Path) -> str:
    d = digest(params)
    path.write_text(json.dumps({"digest": d, "params": params}, indent=1), encoding="utf-8")
    return d


def load_frozen(path: Path) -> dict:
    blob = json.loads(path.read_text(encoding="utf-8"))
    if digest(blob["params"]) != blob["digest"]:
        raise I.InterfaceError("frozen FLIP-K2 parameters do not match their digest")
    if blob["params"]["features"] != list(FEATURES):
        raise I.InterfaceError("frozen FLIP-K2 features do not match the engine K feature order")
    return blob["params"], blob["digest"]


def emit(params: dict, digest_value: str, feats: dict, market_ticker: str, side: str, decision_t: float,
         emitted_at: float, newest_input_t: float) -> I.EngineOutput:
    common = dict(engine_id="K", engine_version=VERSION, model_digest=digest_value, market_ticker=market_ticker,
                  side=side, decision_t=decision_t, emitted_at=emitted_at,
                  input_receipts={"last2_window": newest_input_t}, horizon_s=HORIZON_S)
    row = [feats.get(f) for f in FEATURES]
    if any(v is None for v in row):
        return I.make(**common, probability=None, abstain=True, abstain_reason="missing_feature")
    return I.make(**common, probability=predict(params, row))
