"""MASTER calibration (R90-122). DEVELOPMENT ONLY. Software: reliability and Platt calibration, sample floor enforced.

- reliability(probs, outcomes, bins): reports per-bin mean forecast, observed rate and count. Refuses fewer than MIN_N
  points (status insufficient, no rate reported).
- fit_platt(probs, outcomes): logistic recalibration of logit(p) on the CALIBRATION split only. Refuses below MIN_N or
  when the outcome has a single class. Returns a, b and a digest; the caller must not reuse the calibration split for
  evaluation.
Fitting on the real calibration window is AWAITING DATA (no eligible recordings exist).
"""
from __future__ import annotations

import hashlib
import math

import numpy as np

MIN_N = 100


def reliability(probs, outcomes, bins: int = 10) -> dict:
    p = np.asarray(probs, dtype=float)
    y = np.asarray(outcomes, dtype=float)
    if len(p) < MIN_N:
        return {"status": "insufficient", "n": int(len(p)), "min_n": MIN_N, "bins": None}
    if np.any(~np.isfinite(p)) or np.any((p < 0) | (p > 1)):
        raise ValueError("probabilities must be finite and in [0, 1]")
    edges = np.linspace(0.0, 1.0, bins + 1)
    idx = np.clip(np.digitize(p, edges[1:-1]), 0, bins - 1)
    out = []
    for b in range(bins):
        m = idx == b
        n = int(m.sum())
        out.append({"bin": b, "n": n,
                    "mean_forecast": float(p[m].mean()) if n else None,
                    "observed_rate": float(y[m].mean()) if n else None})
    return {"status": "ok", "n": int(len(p)), "min_n": MIN_N, "bins": out}


def _logit(p):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


def fit_platt(probs, outcomes, steps: int = 2000, lr: float = 0.05) -> dict:
    p = np.asarray(probs, dtype=float)
    y = np.asarray(outcomes, dtype=float)
    if len(p) < MIN_N:
        return {"status": "insufficient", "n": int(len(p)), "min_n": MIN_N}
    if len(set(y.tolist())) < 2:
        return {"status": "insufficient", "reason": "single_class", "n": int(len(p))}
    x = _logit(p)
    a, b = 1.0, 0.0
    for _ in range(steps):
        z = a * x + b
        q = 1.0 / (1.0 + np.exp(-z))
        g = q - y
        a -= lr * float(np.mean(g * x))
        b -= lr * float(np.mean(g))
    digest = hashlib.sha256(f"{a:.12f},{b:.12f},{len(p)}".encode()).hexdigest()
    return {"status": "ok", "a": float(a), "b": float(b), "n_calibration": int(len(p)), "digest": digest}


def apply_platt(cal: dict, probs):
    if cal.get("status") != "ok":
        raise ValueError("calibration is not fitted")
    z = cal["a"] * _logit(np.asarray(probs, dtype=float)) + cal["b"]
    return 1.0 / (1.0 + np.exp(-z))
