"""Audit the frozen FIRST 6 MIN model and optionally its immutable shadow records."""

import argparse
import hashlib
import json
import math
import sqlite3
import statistics
from collections import Counter
from contextlib import closing
from pathlib import Path

from src.signals_display import first6


def _sigmoid(logit):
    return 1 / (1 + math.exp(-logit))


def audit(ledger=None):
    names = ("return_1m", "return_5m", "return_15m", "ema9_ema21", "return_60m")
    coefficients = first6.W[1:]
    threshold = first6.THRESHOLD
    clip = first6.STANDARDIZED_CLIP
    intercept = first6.W[0]
    swing = clip * sum(map(abs, coefficients))
    lower, upper = (_sigmoid(intercept + delta) for delta in (-swing, swing))
    artifact = {"version": first6.VERSION, "mean": first6.MU, "scale": first6.SD,
                "weights": first6.W, "threshold": threshold, "standardized_clip": clip}
    report = {
        "model_version": first6.VERSION,
        "parameter_sha256": hashlib.sha256(json.dumps(artifact, sort_keys=True).encode()).hexdigest(),
        "intercept_only_probability_up": _sigmoid(intercept),
        "probability_up_outer_bounds": [lower, upper],
        "up_reachable_within_clip_box": upper >= threshold,
        "down_reachable_within_clip_box": lower <= 1 - threshold,
        "threshold": threshold,
        "feature_coefficients": dict(zip(names, coefficients, strict=True)),
        "feature_max_absolute_logit_contributions": {
            name: clip * abs(weight) for name, weight in zip(names, coefficients, strict=True)
        },
        "bounds_scope": "Outer bounds treat standardized features as independently movable; real features may span less.",
    }
    if ledger is None:
        return report
    counts, mismatches, outside = Counter(), 0, 0
    probabilities = []
    uri = Path(ledger).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        conn.execute("PRAGMA query_only=ON")
        for probability, direction in conn.execute("SELECT p_up, direction FROM first6 WHERE version=?", (first6.VERSION,)):
            if type(probability) not in (float, int) or not math.isfinite(probability) or not 0 <= probability <= 1:
                counts["INVALID_PROBABILITY"] += 1
                continue
            probabilities.append(probability)
            counts[direction if direction in ("UP", "DOWN", "WAIT") else "INVALID_DIRECTION"] += 1
            expected = "UP" if probability >= threshold else "DOWN" if probability <= 1 - threshold else "WAIT"
            mismatches += direction != expected
            outside += not lower - 1e-12 <= probability <= upper + 1e-12
    report["stored_shadow_records"] = {
        "counts": dict(counts), "call_mismatches": mismatches, "outside_parameter_bounds": outside,
        "min_probability_up": min(probabilities, default=None),
        "max_probability_up": max(probabilities, default=None),
        "probability_up_stddev": statistics.pstdev(probabilities) if probabilities else None,
    }
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", help="Optional read-only shadow SQLite export. No outcome table is read.")
    print(json.dumps(audit(parser.parse_args().ledger), indent=2))
