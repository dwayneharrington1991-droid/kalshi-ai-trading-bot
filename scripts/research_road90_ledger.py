"""Prediction and outcome ledger (R90-129). DEVELOPMENT ONLY. Append-only JSON lines.

- record_prediction(): writes a prediction with a fresh id. Refused unless emitted_at <= decision_t (no look-ahead),
  and it must carry a model digest when it has a probability. Written once; ids never reused.
- record_outcome(): attaches an outcome to an EXISTING prediction id, only if the outcome time is after decision_t.
  An outcome cannot be recorded twice for the same id, and cannot be recorded before its prediction exists.
- joined(): returns predictions with their outcome (or None), never edits history.
Ledger file is local research data. Shadow outputs can be piped in, but nothing here sends anything.
"""
from __future__ import annotations

import json
import math
import os
import uuid
from pathlib import Path


def fee_cents(p: float, contracts: int = 1) -> int:
    """Repository fee formula (research only; NOT verified against the official Kalshi schedule):
    ceil(0.07 * contracts * P * (1 - P) * 100) cents, rounded up to the whole cent with a 1e-9 float tolerance."""
    if not 0.0 < p < 1.0:
        raise ValueError("price must be strictly between 0 and 1 dollars")
    return math.ceil(0.07 * contracts * p * (1.0 - p) * 100.0 - 1e-9)


class LedgerRefused(ValueError):
    pass


def _append(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(obj, sort_keys=True) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def _read(path: Path) -> list:
    if not Path(path).exists():
        return []
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


def record_prediction(path: Path, *, engine: str, market_ticker: str, side: str, decision_t: float,
                      emitted_at: float, probability, model_digest, horizon_s) -> str:
    if emitted_at > decision_t:
        raise LedgerRefused("emitted_at after decision_t (look-ahead)")
    if probability is not None and model_digest is None:
        raise LedgerRefused("a probability needs a model digest")
    pid = uuid.uuid4().hex
    _append(Path(path), {"type": "prediction", "id": pid, "engine": engine, "market_ticker": market_ticker,
                         "side": side, "decision_t": float(decision_t), "emitted_at": float(emitted_at),
                         "probability": probability, "model_digest": model_digest, "horizon_s": horizon_s})
    return pid


def record_outcome(path: Path, *, prediction_id: str, outcome_t: float, outcome) -> None:
    rows = _read(Path(path))
    preds = {r["id"]: r for r in rows if r["type"] == "prediction"}
    if prediction_id not in preds:
        raise LedgerRefused("no such prediction id")
    if any(r["type"] == "outcome" and r["prediction_id"] == prediction_id for r in rows):
        raise LedgerRefused("outcome already recorded for this prediction")
    if outcome_t <= preds[prediction_id]["decision_t"]:
        raise LedgerRefused("outcome time must be after decision_t")
    _append(Path(path), {"type": "outcome", "prediction_id": prediction_id, "outcome_t": float(outcome_t),
                         "outcome": outcome})


def joined(path: Path) -> list:
    rows = _read(Path(path))
    outs = {r["prediction_id"]: r for r in rows if r["type"] == "outcome"}
    return [{**r, "outcome": (outs.get(r["id"]) or {}).get("outcome")}
            for r in rows if r["type"] == "prediction"]
