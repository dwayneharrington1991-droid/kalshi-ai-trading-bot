"""Append-only prediction outcome ledger for ROAD TO 90 research (no orders, no alerts).

Each prediction is written BEFORE its outcome exists. Every record carries a SHA-256 over its
canonical content, so later tampering is detectable. An outcome may be attached only after the
prediction's horizon has elapsed on observed data, and it never changes the prediction record.

Fee: the repository's Kalshi fee formula, ceil(0.07 * C * P * (1 - P)) to the cent, for one
contract. The official fee schedule is NOT verified here; net values are labeled as such.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path


def fee_cents(price: float, contracts: int = 1) -> int:
    """Repository fee formula (unverified against the official schedule), rounded up to the cent."""
    return math.ceil(0.07 * contracts * price * (1.0 - price) * 100 - 1e-9)


def _digest(record: dict) -> str:
    body = {k: v for k, v in record.items() if k != "sha256"}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()


def record_prediction(path: Path, prediction: dict) -> dict:
    """Append one prediction. `prediction` must include decision_t, horizon_s, target and model_id."""
    required = ("market", "side", "decision_t", "horizon_s", "entry_ask", "target", "model_id", "probability")
    missing = [k for k in required if prediction.get(k) is None]
    if missing:
        raise ValueError(f"prediction missing fields: {missing}")
    rec = {"kind": "prediction", "recorded_at_wall": prediction.get("recorded_at_wall"), **prediction}
    rec["sha256"] = _digest(rec)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, sort_keys=True) + "\n")
    return rec


def record_outcome(path: Path, prediction_sha: str, observed: dict) -> dict:
    """Attach an outcome to an existing prediction. Refused before the horizon has elapsed."""
    preds = {r["sha256"]: r for r in read(path) if r["kind"] == "prediction"}
    if prediction_sha not in preds:
        raise KeyError("unknown prediction")
    pred = preds[prediction_sha]
    if observed.get("observed_through") is None:
        raise ValueError("outcome needs observed_through (last observed time)")
    if observed["observed_through"] < pred["decision_t"] + pred["horizon_s"]:
        raise ValueError("horizon has not elapsed on observed data; outcome refused")
    if any(r.get("kind") == "outcome" and r.get("prediction_sha256") == prediction_sha for r in read(path)):
        raise ValueError("outcome already recorded for this prediction (append-only)")
    status = observed.get("status")
    if status not in ("hit", "missed", "expired", "unresolved", "not_filled"):
        raise ValueError("status must be hit, missed, expired, unresolved or not_filled")
    rec = {"kind": "outcome", "prediction_sha256": prediction_sha, "status": status,
           "hit_at": observed.get("hit_at"), "exit_bid_at_horizon": observed.get("exit_bid_at_horizon"),
           "observed_through": observed["observed_through"]}
    if status == "hit" and rec["hit_at"] is not None:
        rec["gross_cents"] = round((pred["target"] - pred["entry_ask"]) * 100)
        rec["fee_cents_entry"] = fee_cents(pred["entry_ask"])
        rec["fee_cents_exit"] = fee_cents(pred["target"])
        rec["net_cents_unverified_fee"] = rec["gross_cents"] - rec["fee_cents_entry"] - rec["fee_cents_exit"]
    rec["sha256"] = _digest(rec)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, sort_keys=True) + "\n")
    return rec


def read(path: Path) -> list:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


def verify(path: Path) -> tuple:
    """Return (ok, problems). Every record's digest must match its content."""
    problems = []
    for r in read(path):
        if _digest(r) != r.get("sha256"):
            problems.append(f"digest mismatch: {r.get('kind')}")
    return (not problems), problems


def scoreboard(path: Path) -> dict:
    """Counts and rates from recorded outcomes. Unresolved, expired and not-filled stay in the denominator."""
    recs = read(path)
    preds = [r for r in recs if r["kind"] == "prediction"]
    outs = {r["prediction_sha256"]: r for r in recs if r["kind"] == "outcome"}
    counts = {"predictions": len(preds), "outcomes": len(outs), "pending": len(preds) - len(outs)}
    for s in ("hit", "missed", "expired", "unresolved", "not_filled"):
        counts[s] = sum(1 for o in outs.values() if o["status"] == s)
    nets = [o["net_cents_unverified_fee"] for o in outs.values() if "net_cents_unverified_fee" in o]
    counts["net_cents_total_unverified_fee"] = sum(nets)
    counts["hit_rate_over_all_predictions"] = (counts["hit"] / len(preds)) if preds else None
    return counts
