"""Pinned numerical artifacts for research monitors. No network, deserialization hooks or promotion."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from itertools import islice
import json
import math
from pathlib import Path
import re
from types import MappingProxyType

import numpy as np


SCHEMA = "road90-monitor-head/1"
SHA = re.compile(r"[0-9a-f]{64}")
DATA_NOT_BEFORE = 1797530400  # 2026-12-17 18:00 UTC
MAX_ROWS = 100_000
MIN_MARKETS = 30
MAX_ARTIFACT_BYTES = 128_000


def number(value, lo=-math.inf, hi=math.inf):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value) and lo <= value <= hi
    except OverflowError:
        return False


def digest(value):
    return isinstance(value, str) and SHA.fullmatch(value) is not None


@dataclass(frozen=True)
class TrainingRow:
    market_ticker: str
    opened_at: float
    known_at: float
    features: tuple
    label: float


@dataclass(frozen=True)
class Head:
    settings: dict
    features: tuple
    center: tuple
    scale: tuple
    weights: tuple
    intercept: float
    calibration: tuple
    evaluated_through: float
    assessment_markets: int
    improvement: float
    qualified: bool
    evidence_sha256: str
    model_digest: str

    def predict(self, row):
        if len(row) != len(self.features) or not all(number(x) for x in row):
            return None
        z = [(x - mu) / std for x, mu, std in zip(row, self.center, self.scale)]
        if any(abs(x) > 8 for x in z):
            return None
        raw = sum(x * w for x, w in zip(z, self.weights)) + self.intercept
        if self.settings["family"] == "flip":
            a, b = self.calibration
            raw = _sigmoid(a * raw + b)
        return raw if number(raw) else None


def _sigmoid(value):
    return 1 / (1 + math.exp(-max(-60., min(60., value))))


def _validate_settings(settings):
    if type(settings) is not dict:
        raise ValueError("monitor settings must be an object")
    family = settings.get("family")
    horizons = {"sell": (180, 210, 240, 270, 300), "flip": (5, 10, 15, 20, 30, 45, 60, 120)}
    keys = {"family", "horizon_s", "threshold"}
    if (family not in horizons or settings.get("horizon_s") not in horizons[family]
            or not number(settings.get("threshold"), 0, 1)):
        raise ValueError("unsupported monitor family, horizon or threshold")
    if family == "sell":
        keys |= {"delay_s", "target"}
        if settings.get("delay_s") not in (3, 5, 10, 15) or not number(settings.get("target"), .05, .99):
            raise ValueError("unsupported SELL delay or target")
    if set(settings) != keys:
        raise ValueError("unknown or missing monitor settings")


def _phase(rows, names, classifier):
    rows = list(islice(rows, MAX_ROWS + 1))
    markets = {r.market_ticker for r in rows}
    if len(rows) > MAX_ROWS or len(markets) < MIN_MARKETS:
        raise ValueError("monitor phase exceeds row budget or lacks distinct markets")
    if any(
        not isinstance(r.market_ticker, str) or not r.market_ticker
        or not number(r.opened_at, DATA_NOT_BEFORE)
        or not number(r.known_at, r.opened_at)
        or len(r.features) != len(names)
        or not all(number(x) for x in r.features)
        or not number(r.label, -1, 1)
        or (classifier and r.label not in (0, 1))
        for r in rows
    ):
        raise ValueError("invalid feature/label or pre-boundary monitor row")
    y = np.array([r.label for r in rows], dtype=float)
    if classifier and len(np.unique(y)) != 2:
        raise ValueError("FLIP phases must contain both outcomes")
    return (np.array([r.features for r in rows], dtype=float), y, markets,
            min(r.opened_at for r in rows), max(r.known_at for r in rows), rows)


def _canonical(record):
    return json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def freeze_head(settings, names, fit_rows, calibration_rows, independent_rows, evidence_sha256):
    """Fit, calibrate and assess distinct eligible cohorts supplied by the registered runner.

    The caller verifies recording eligibility and binds its provenance manifest digest.
    Qualification only opens the research monitor and requires an improvement on held-out
    squared error against a constant fit-set baseline. It implies no live activation.
    """
    from sklearn.linear_model import LogisticRegression, Ridge
    from sklearn.preprocessing import StandardScaler

    _validate_settings(settings)
    if not digest(evidence_sha256) or not names or len(names) > 32 or len(set(names)) != len(names):
        raise ValueError("missing monitor evidence or invalid feature schema")
    classifier = settings["family"] == "flip"
    fit, cal, assess = (_phase(rows, names, classifier) for rows in
                        (fit_rows, calibration_rows, independent_rows))
    if (fit[2] & cal[2] or fit[2] & assess[2] or cal[2] & assess[2]
            or fit[4] >= cal[3] or cal[4] >= assess[3]):
        raise ValueError("monitor phases must be chronology-purged and market disjoint")
    prep = StandardScaler().fit(fit[0])
    raw = LogisticRegression(C=.1, max_iter=300) if classifier else Ridge(alpha=10.)
    raw.fit(prep.transform(fit[0]), fit[1])
    weights = np.asarray(raw.coef_, dtype=float).reshape(-1)
    intercept = float(np.asarray(raw.intercept_).reshape(-1)[0])
    uncalibrated = prep.transform(cal[0]) @ weights + intercept
    if classifier:
        calibrated = LogisticRegression(C=1., max_iter=300).fit(uncalibrated[:, None], cal[1])
        a, b = float(calibrated.coef_[0, 0]), float(calibrated.intercept_[0])
    else:
        a, b = 1., float(np.mean(cal[1] - uncalibrated))
    prediction = a * (prep.transform(assess[0]) @ weights + intercept) + b
    if classifier:
        prediction = 1 / (1 + np.exp(-np.clip(prediction, -60., 60.)))
    groups = {}
    for row, value, predicted in zip(assess[5], assess[1], prediction):
        paired = (value - fit[1].mean()) ** 2 - (value - predicted) ** 2
        groups.setdefault(row.market_ticker, []).append(paired)
    improvement = float(np.mean([np.mean(values) for values in groups.values()]))
    if not classifier:
        intercept += b
    record = {"schema": SCHEMA, "settings": settings, "features": list(names), "center": prep.mean_.tolist(),
              "scale": prep.scale_.tolist(), "weights": weights.tolist(), "intercept": intercept,
              "calibration": [a, b] if classifier else [], "evaluated_through": assess[4],
              "assessment_markets": len(assess[2]), "improvement": improvement, "qualified": improvement > 0,
              "evidence_sha256": evidence_sha256}
    return _canonical(record)


def load_head(path: Path, expected_digest, family, names) -> Head:
    if not digest(expected_digest):
        raise ValueError("a pinned monitor artifact digest is required")
    with path.open("rb") as source:
        data = source.read(MAX_ARTIFACT_BYTES + 1)
    if len(data) > MAX_ARTIFACT_BYTES or sha256(data).hexdigest() != expected_digest:
        raise ValueError("monitor artifact too large or digest mismatch")
    row = json.loads(data)
    if type(row) is not dict or row.get("schema") != SCHEMA:
        raise ValueError("malformed monitor artifact")
    _validate_settings(row.get("settings"))
    if row["settings"]["family"] != family or row.get("features") != list(names):
        raise ValueError("wrong monitor family or feature schema")
    for key in ("center", "scale", "weights"):
        if (not isinstance(row.get(key), list) or len(row[key]) != len(names)
                or not all(number(x) and (key != "scale" or x > 0) for x in row[key])):
            raise ValueError(f"invalid monitor model {key}")
    if (not number(row.get("intercept")) or not number(row.get("evaluated_through"), DATA_NOT_BEFORE)
            or type(row.get("assessment_markets")) is not int or row["assessment_markets"] < MIN_MARKETS
            or not number(row.get("improvement"), -4, 4) or type(row.get("qualified")) is not bool
            or row["qualified"] != (row["improvement"] > 0) or not digest(row.get("evidence_sha256"))):
        raise ValueError("invalid monitor chronology, evidence or qualification")
    cal = row.get("calibration")
    if (not isinstance(cal, list) or len(cal) != (2 if family == "flip" else 0)
            or not all(number(x) for x in cal)):
        raise ValueError("invalid monitor calibration")
    return Head(MappingProxyType(row["settings"]), tuple(names), tuple(row["center"]), tuple(row["scale"]), tuple(row["weights"]),
                row["intercept"], tuple(cal), row["evaluated_through"], row["assessment_markets"],
                row["improvement"], row["qualified"], row["evidence_sha256"], expected_digest)


@dataclass(frozen=True)
class ContextPoint:
    market_ticker: str
    side: str
    event_at: float
    received_at: float
    value: float


def context_vector(context, market, side, decision, names):
    """Join separately authorized decision-time features without filling unknown values."""
    values = []
    for name in names:
        item = (context or {}).get(name)
        if (not isinstance(item, ContextPoint) or (item.market_ticker, item.side) != (market, side)
                or not number(item.event_at, decision - 5, decision)
                or not number(item.received_at, item.event_at, decision) or not number(item.value)):
            return None
        values.append(item.value)
    return tuple(values)


def book_prefix(rows, decision):
    """Candidate recording rows use seconds after verified market open, just like the benchmark."""
    prefix, previous_t = [], -1
    for row in islice(rows, 9001):
        if len(prefix) >= 9000:
            return None
        t = row.get("t")
        if not number(t, 0, 899.999999) or t <= previous_t:
            return None
        if t > decision:
            break
        previous_t = t
        prefix.append(row)
    return prefix


def quote_record(quote, side, opened_at):
    from research_scalp import SIDES

    bid, ask, _, row = quote
    _, ask_size, _, bid_size = SIDES[side]
    return {"bid": bid, "ask": ask, "bid_size": row[bid_size], "ask_size": row[ask_size],
            "received_at": opened_at + row["t"] - row["quote_age"]}


def result(kind, market, side, decision, close, horizon, head=None, quote=None, reason=None):
    return {"schema": "road90-monitor-research/1", "kind": kind, "market_ticker": market, "side": side,
            "decision_t": decision, "close_t": close, "quote": quote, "horizon_s": horizon, "probability": None,
            "eligible": False, "abstention_reason": reason,
            "model_digest": head.model_digest if head else None,
            "research_only": True, "alert": False, "order": False}


def market_clock(market, side, opened_at, close_at, decision_at):
    return (isinstance(market, str) and bool(market.strip()) and side in ("UP", "DOWN")
            and number(opened_at, DATA_NOT_BEFORE) and number(close_at)
            and close_at - opened_at == 900 and number(decision_at, opened_at, close_at)
            and decision_at < close_at)
