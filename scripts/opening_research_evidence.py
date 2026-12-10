"""Read-only evidence validation for offline prediction audits."""

import math
import sqlite3
from datetime import timedelta
from pathlib import Path

from scoreboard7 import _table, _ts


def probability(value):
    return type(value) in (int, float) and 0 <= value <= 1


def reader(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)


def official_settlements(db):
    conflicts = set()
    if _table(db, "official_outcome_conflicts"):
        conflicts = {t for (t,) in db.execute("SELECT ticker FROM official_outcome_conflicts")}
    verified = {}
    for ticker, opening, direction, observed in db.execute("SELECT ticker,opens_at,outcome,seen_at FROM outcomes7"):
        start, seen = _ts(opening), _ts(observed)
        if ticker in conflicts or start is None or seen is None or start.timestamp() % 900:
            continue
        if seen >= start + timedelta(minutes=15) and direction in ("UP", "DOWN"):
            entries = verified.setdefault(ticker, set())
            entries.add((start, direction, seen))
    return {ticker: next(iter(entries)) for ticker, entries in verified.items() if len(entries) == 1}


def classify_opening(record, opening, close):
    """Classify clocks from the immutable record. Legacy locks remain unproved."""
    if record is None:
        return "MISSING"
    if record.get("reconstructed") is True:
        return "RETROSPECTIVE"
    published = _ts(record.get("recorded_at"))
    if published is None:
        return "UNVERIFIED"
    inference = _ts(record.get("inferred_at"))
    receipt = _ts(record.get("latest_feature_received_at"))
    if published >= close or (inference is not None and inference >= close):
        return "RETROSPECTIVE"
    if inference is None or receipt is None or not receipt <= inference <= published:
        return "UNVERIFIED"
    if published <= opening:
        return "OPENING_PROSPECTIVE"
    return "DELAYED_OPENING_SNAPSHOT" if receipt <= opening else "BEFORE_SETTLEMENT"


def diagnostics(values, labels):
    """Probability metrics on a previously validated matched sample."""
    epsilon = 1e-12
    bins = {}
    loss = 0.0
    for p, y in zip(values, labels, strict=True):
        bounded = min(1 - epsilon, max(epsilon, p))
        loss -= math.log(bounded if y else 1 - bounded)
        bucket = bins.setdefault(min(9, int(p * 10)), [0, 0.0, 0])
        bucket[0] += 1
        bucket[1] += p
        bucket[2] += y
    return {"log_loss": loss / len(labels) if labels else None,
            "calibration": [{"bin": index, "n": n, "mean_probability": pred / n, "up_rate": actual / n}
                            for index, (n, pred, actual) in sorted(bins.items())]}
