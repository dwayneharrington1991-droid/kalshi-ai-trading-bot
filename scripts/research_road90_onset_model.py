"""Separate predictive model for 10-15 s reversal ONSET (DEVELOPMENT ONLY). Software only.

Not the developing-reversal baseline. Features are causal (decision-time samples only). The label is supplied by the
caller; the default is a PROPOSED onset label, not registered. Training refuses non-chronological splits and missing
labels. Nothing here is trained on real data. Synthetic tests check mechanics only, not predictive skill.

Features at time t (dollars, side's executable ask): level, change over 5/10/15 s, log depth.
Model: L2-regularised logistic regression fitted by gradient descent on TRAIN only (standardised with train stats).
"""
from __future__ import annotations

import bisect
import hashlib
import json
import math

import numpy as np

FEATURES = ("ask", "d5", "d10", "d15", "log_depth")
LOOKBACKS = (5.0, 10.0, 15.0)


def _at_or_before(times, values, t):
    i = bisect.bisect_right(times, t) - 1
    return None if i < 0 else values[i]


def features(samples: dict, t: float):
    """samples: {'times','ask','depth'} for one side; returns a feature list or None (missing history)."""
    times, asks, depth = samples["times"], samples["ask"], samples["depth"]
    now = _at_or_before(times, asks, t)
    dep = _at_or_before(times, depth, t)
    if now is None or dep is None or dep <= 0:
        return None
    diffs = []
    for lb in LOOKBACKS:
        then = _at_or_before(times, asks, t - lb)
        if then is None:
            return None
        diffs.append(now - then)
    return [now, diffs[0], diffs[1], diffs[2], math.log(dep)]


def chronological_split(market_order: list, train_frac=0.6, val_frac=0.2):
    """market_order: market ids sorted by open time. Returns (train, val, test) lists; refuses unsorted input."""
    if market_order != sorted(market_order):
        raise ValueError("markets must be supplied in chronological (sorted) order")
    n = len(market_order)
    a = int(n * train_frac)
    b = int(n * (train_frac + val_frac))
    return market_order[:a], market_order[a:b], market_order[b:]


class OnsetModel:
    def __init__(self, l2: float = 1e-2, lr: float = 0.1, epochs: int = 500):
        self.l2, self.lr, self.epochs = l2, lr, epochs
        self.mu = self.sd = self.w = None
        self.b = 0.0

    def fit(self, X, y):
        X = np.asarray(X, dtype=float)
        y = np.asarray(y, dtype=float)
        if len(X) == 0 or len(X) != len(y):
            raise ValueError("training data missing or misaligned")
        if not set(np.unique(y)).issubset({0.0, 1.0}):
            raise ValueError("labels must be 0 or 1")
        self.mu = X.mean(axis=0)
        self.sd = X.std(axis=0) + 1e-12
        Z = (X - self.mu) / self.sd
        self.w = np.zeros(Z.shape[1])
        self.b = 0.0
        for _ in range(self.epochs):
            p = 1.0 / (1.0 + np.exp(-(Z @ self.w + self.b)))
            g = Z.T @ (p - y) / len(y) + self.l2 * self.w
            gb = float(np.mean(p - y))
            self.w -= self.lr * g
            self.b -= self.lr * gb
        return self

    def predict_proba(self, X):
        if self.w is None:
            raise RuntimeError("model not fitted")
        Z = (np.asarray(X, dtype=float) - self.mu) / self.sd
        return 1.0 / (1.0 + np.exp(-(Z @ self.w + self.b)))

    def digest(self) -> str:
        blob = json.dumps({"w": self.w.tolist(), "b": self.b, "mu": self.mu.tolist(), "sd": self.sd.tolist(),
                           "features": FEATURES}, sort_keys=True)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def brier(p, y) -> float:
    p = np.asarray(p, dtype=float)
    y = np.asarray(y, dtype=float)
    return float(np.mean((p - y) ** 2))
