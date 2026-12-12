"""Prediction and outcome ledger (R90-129). DEVELOPMENT ONLY. Append-only JSON lines.

- record_prediction(): writes a prediction with a fresh id. Refused unless emitted_at <= decision_t (no look-ahead),
  and it must carry a model digest when it has a probability. Written once; ids never reused.
- record_outcome(): attaches an outcome to an EXISTING prediction id, only if the outcome time is after decision_t.
  An outcome cannot be recorded twice for the same id, and cannot be recorded before its prediction exists.
- joined(): returns predictions with their outcome (or None), never edits history.
Ledger file is local research data. Shadow outputs can be piped in, but nothing here sends anything.
"""
from __future__ import annotations

import collections
import hashlib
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


def fee_cents(price: float, contracts: int = 1) -> int:
    """Legacy research fee assumption, rounded up per order."""
    return math.ceil(0.07 * contracts * price * (1.0 - price) * 100 - 1e-9)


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


def _record_prediction_v1(path: Path, *, engine: str, market_ticker: str, side: str, decision_t: float,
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


def _record_outcome_v1(path: Path, *, prediction_id: str, outcome_t: float, outcome) -> None:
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


# ---------------------------------------------------------------------------------------------------------------
# Versioned compatibility layer (90171). Two record formats live in one append-only file:
#   v1 (cccfe8e, this module's original API): {"type": "prediction"|"outcome", ...}; ids are uuid4 hex; no hashes.
#   v2 (84a6487 generator): {"kind": "prediction"|"outcome", ..., "sha256": ...}; each record is hashed over its
#       canonical JSON body; outcomes reference predictions by "prediction_sha256" and carry "status" at top level.
# The dispatchers below keep every v1 call exactly as before; a dict argument or a hash argument selects v2.
# ---------------------------------------------------------------------------------------------------------------

V2_PREDICTION_FIELDS = ("market", "side", "decision_t", "horizon_s", "target", "model_id")


def _canonical_sha256(body: dict) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _record_prediction_v2(path: Path, fields: dict) -> dict:
    missing = [k for k in V2_PREDICTION_FIELDS if k not in fields]
    if missing:
        raise LedgerRefused(f"v2 prediction missing fields: {missing}")
    body = {**fields, "kind": "prediction"}
    body.pop("sha256", None)
    record = {**body, "sha256": _canonical_sha256(body)}
    _append(Path(path), record)
    return record


def _record_outcome_v2(path: Path, prediction_sha256: str, outcome: dict) -> dict:
    rows = _read(Path(path))
    preds = {r["sha256"] for r in rows if r.get("kind") == "prediction"}
    if prediction_sha256 not in preds:
        raise LedgerRefused("no such v2 prediction sha256")
    if any(r.get("kind") == "outcome" and r.get("prediction_sha256") == prediction_sha256 for r in rows):
        raise LedgerRefused("outcome already recorded for this v2 prediction")
    if "status" not in outcome:
        raise LedgerRefused("v2 outcome needs a status")
    body = {**outcome, "kind": "outcome", "prediction_sha256": prediction_sha256}
    body.pop("sha256", None)
    record = {**body, "sha256": _canonical_sha256(body)}
    _append(Path(path), record)
    return record


def record_prediction(path: Path, *args, **kwargs):
    """v2 when given a dict (returns the stored record with its sha256); otherwise the original v1 API (returns id)."""
    if args and isinstance(args[0], dict):
        return _record_prediction_v2(Path(path), args[0])
    return _record_prediction_v1(path, *args, **kwargs)


def record_outcome(path: Path, *args, **kwargs):
    """v2 when given (prediction_sha256, outcome dict); otherwise the original v1 keyword API."""
    if len(args) == 2 and isinstance(args[0], str) and isinstance(args[1], dict):
        _record_outcome_v2(Path(path), args[0], args[1])
        return None
    return _record_outcome_v1(path, *args, **kwargs)


def read(path: Path) -> list:
    """All records in file order, both formats, exactly as stored."""
    return _read(Path(path))


def verify(path: Path):
    """(ok, problems). v2: every hash must match its canonical body, outcomes must reference an existing v2
    prediction, and at most one outcome per prediction. v1: prediction ids unique, outcomes reference existing
    predictions and come after decision_t (v1 records carry no hashes, so tampering is not detectable there)."""
    problems = []
    rows = _read(Path(path))
    v2_pred_hashes = set()
    v2_outcomes = collections.Counter()
    v1_ids = {}
    for idx, r in enumerate(rows):
        if r.get("kind") in ("prediction", "outcome"):
            body = {k: v for k, v in r.items() if k != "sha256"}
            if _canonical_sha256(body) != r.get("sha256"):
                problems.append(f"line {idx + 1}: sha256 mismatch ({r.get('kind')})")
            if r["kind"] == "prediction":
                v2_pred_hashes.add(r.get("sha256"))
            else:
                v2_outcomes[r.get("prediction_sha256")] += 1
        elif r.get("type") == "prediction":
            if r["id"] in v1_ids:
                problems.append(f"line {idx + 1}: duplicate v1 prediction id")
            v1_ids[r["id"]] = r
        elif r.get("type") == "outcome":
            pred = v1_ids.get(r.get("prediction_id"))
            if pred is None:
                problems.append(f"line {idx + 1}: v1 outcome for unknown prediction")
            elif r["outcome_t"] <= pred["decision_t"]:
                problems.append(f"line {idx + 1}: v1 outcome not after decision_t")
        else:
            problems.append(f"line {idx + 1}: unknown record")
    for ph, n in v2_outcomes.items():
        if ph not in v2_pred_hashes:
            problems.append("v2 outcome for unknown prediction")
        if n > 1:
            problems.append("v2 prediction has more than one outcome")
    return (not problems), problems
