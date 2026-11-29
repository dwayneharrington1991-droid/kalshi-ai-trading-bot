"""Read-only FIRST 6 MIN price development using a verified pre-freeze export."""

import argparse
import gzip
import hashlib
import json
import math
from datetime import timedelta, timezone
from pathlib import Path

import numpy as np

from export_first6_dev import CANDLE_SOURCES, DEFAULT_SINCE, QUOTE_SOURCES, SCHEMA
from research_order_flow_value import (
    DEVELOPMENT_END, PROTECTED_PROGRAMS, _fit, _logit, _metrics, _nested_blocks, _predict, _ts, _training_arrays,
)

THRESHOLD = .55
DEVELOPMENT_THRESHOLDS = (.55, .60, .65, .70, .80, .90)
PENALTIES = (.1, 1., 10., 100.)
FEATURES = {
    "momentum": ("return_1m", "return_5m", "return_15m"),
    "normalized": ("return_1m", "return_5m", "return_15m", "volatility", "normalized_5m", "reversal"),
    "interactions": ("return_1m", "return_5m", "return_15m", "volatility", "normalized_5m", "reversal",
                     "volatility_x_return", "momentum_x_reversal"),
    "top_of_book": ("return_1m", "return_5m", "return_15m", "volatility", "normalized_5m", "reversal",
                    "coinbase_spread", "kraken_spread", "cross_venue_mid"),
}


def _digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _positive(value):
    if type(value) not in (int, float, str):
        raise ValueError("invalid positive numeric field")
    value = float(value)
    if not math.isfinite(value) or value <= 0:
        raise ValueError("invalid positive numeric field")
    return value


def _protected(data):
    inventory = json.loads(data)
    if not isinstance(inventory, dict) or set(inventory) != PROTECTED_PROGRAMS:
        raise ValueError("supply opening-time inventories for V1–V5, OF1 and OF2")
    times = set()
    for program, entries in inventory.items():
        if not isinstance(entries, list) or not entries:
            raise ValueError(f"missing protected opening inventory for {program}")
        starts = [_ts(item, program) for item in entries]
        if any(start.timestamp() % 900 for start in starts) or len(set(starts)) != len(starts):
            raise ValueError(f"invalid or duplicate protected opening in {program}")
        times.update(starts)
    return times


def _midpoint(quotes, decision):
    eligible = {}
    for quote in quotes:
        if not quote.get("event_time") or not quote.get("quote_received_at"):
            continue
        event = _ts(quote["event_time"], "quote event")
        receipt = _ts(quote["quote_received_at"], "quote receipt")
        stored = _ts(quote["row_timestamp"], "quote journal timestamp")
        if not decision - timedelta(seconds=15) <= event <= receipt <= stored <= decision:
            continue
        try:
            bid, ask = _positive(quote["bid"]), _positive(quote["ask"])
        except (KeyError, ValueError):
            continue
        if bid > ask:
            continue
        key = (event, receipt)
        eligible.setdefault(key, set()).add((bid, ask))
    if not eligible:
        return None
    latest = eligible[max(eligible)]
    if len(latest) != 1:
        return None
    bid, ask = latest.pop()
    mid = bid + (ask - bid) / 2
    return mid, (ask - bid) / mid


def _features(row, decision):
    prices = {}
    close_at_open = None
    starts = set()
    opening = int(decision.timestamp())
    for candle in row["candles"]:
        start = candle["start"]
        if (type(start) is not int or start % 60 or not opening - 65 * 60 <= start < opening
                or start in starts or candle["source"] not in CANDLE_SOURCES):
            raise ValueError("invalid, duplicate or unverifiable Coinbase candle")
        starts.add(start)
        receipt = _ts(candle["first_received_at"], "candle receipt")
        if receipt.timestamp() < start + 60:
            raise ValueError("candle received before close")
        close = _positive(candle["close"])
        if start == opening - 60:
            close_at_open = (close, receipt, candle["source"])
        if receipt <= decision:
            prices[start] = close
    # The final pre-open candle usually arrives after the decision. Anchor
    # every feature at the same guaranteed closed interval and never carry gaps forward.
    expected = range(opening - 62 * 60, opening - 60, 60)
    if any(start not in prices for start in expected):
        return {}, close_at_open
    levels = np.log([prices[start] for start in expected])
    returns = np.diff(levels)
    short, medium, long = (float(levels[-1] - levels[-1 - n]) for n in (1, 5, 15))
    volatility = float(np.std(returns))
    reversal = short - medium / 5
    features = {"return_1m": short, "return_5m": medium, "return_15m": long, "volatility": volatility,
                "normalized_5m": medium / max(volatility * math.sqrt(5), 1e-6), "reversal": reversal,
                "volatility_x_return": volatility * medium, "momentum_x_reversal": medium * reversal}
    cb, kr = (_midpoint(row["quotes"].get(venue, []), decision) for venue in QUOTE_SOURCES[:2])
    if cb is not None and kr is not None:
        features.update(coinbase_spread=cb[1], kraken_spread=kr[1], cross_venue_mid=math.log(cb[0]) - math.log(kr[0]))
    return features, close_at_open


def _label(raw, decision, opening_reference, generated):
    if raw is None:
        return None, None
    if (raw["target"] != "first6" or raw["source"] != "Coinbase one-minute closes (btc_candles)"
            or raw["reference_open_source"] not in CANDLE_SOURCES or raw["reference_6m_source"] not in CANDLE_SOURCES):
        raise ValueError("unverified FIRST 6 MIN outcome source")
    first, last = _positive(raw["reference_open"]), _positive(raw["reference_6m"])
    first_at = _ts(raw["reference_open_received_at"], "opening reference receipt")
    last_at = _ts(raw["reference_6m_received_at"], "minute-six receipt")
    available = _ts(raw["label_observed_at"], "label availability")
    if (not decision <= first_at <= available <= generated
            or not decision + timedelta(minutes=6) <= last_at <= available
            or available != max(first_at, last_at)
            or opening_reference != (first, first_at, raw["reference_open_source"])):
        raise ValueError("invalid FIRST 6 MIN outcome chronology or opening reference")
    expected = "UP" if last > first else "DOWN" if last < first else "FLAT"
    if raw["outcome"] != expected:
        raise ValueError("label disagrees with independently recomputed Coinbase move")
    return {"UP": 1, "DOWN": 0, "FLAT": None}[expected], available


def load_export(directory, manifest_sha256, inventory, inventory_sha256):
    manifest_bytes = (directory / "MANIFEST.json").read_bytes()
    inventory_bytes = inventory.read_bytes()
    if (hashlib.sha256(manifest_bytes).hexdigest() != manifest_sha256
            or hashlib.sha256(inventory_bytes).hexdigest() != inventory_sha256):
        raise ValueError("manifest or protected inventory SHA-256 mismatch")
    manifest = json.loads(manifest_bytes)
    if manifest.get("schema") != SCHEMA:
        raise ValueError("re-export with the source-aware FIRST 6 MIN exporter")
    protected = _protected(inventory_bytes)
    records = directory / "markets.jsonl.gz"
    if _digest(records) != manifest["files"][records.name]:
        raise ValueError("archive SHA-256 mismatch")
    start, end = (_ts(value, "export window").astimezone(timezone.utc) for value in manifest["window"])
    generated = _ts(manifest["generated_at"], "export generation")
    # The legacy export ends at 06:15 UTC. The earlier development boundary
    # also applies to outcome evidence, not just to decisions.
    if not DEFAULT_SINCE <= start < end <= DEVELOPMENT_END + timedelta(minutes=15) or end > generated:
        raise ValueError("invalid pre-freeze export window")
    if start.timestamp() % 900 or end.timestamp() % 900:
        raise ValueError("export window must align to 15-minute openings")
    rows = []
    expected = start
    with gzip.open(records, "rt", encoding="utf-8") as handle:
        for line in handle:
            raw = json.loads(line)
            decision = _ts(raw["opens_at"], "market opening").astimezone(timezone.utc)
            if (decision != expected or decision >= end or _ts(raw["feature_cutoff"], "feature cutoff") != decision
                    or raw["market_id"] != f"KXBTC15M@{decision.isoformat()}"):
                raise ValueError("missing, duplicate or misaligned market opening")
            expected += timedelta(minutes=15)
            if decision in protected:
                raise ValueError("export overlaps a protected opening")
            if decision >= DEVELOPMENT_END:
                continue
            features, reference = _features(raw, decision)
            label, available = _label(raw["label"], decision, reference, generated)
            rows.append({"decision_at": decision, "label_at": available, "y": label, "features": features})
    if expected != end or manifest["counts"]["markets"] != (end - start) // timedelta(minutes=15):
        raise ValueError("manifest count or archive opening coverage mismatch")
    if _digest(records) != manifest["files"][records.name]:
        raise ValueError("archive changed while being read")
    return rows


def _models(blocks, candidates):
    fit, tune, calibration = blocks
    models = {}
    for name, features in candidates.items():
        x_fit, y_fit = _training_arrays(fit, features)
        x_tune, y_tune = _training_arrays(tune, features)
        scored = []
        for penalty in PENALTIES:
            model = _fit(x_fit, y_fit, penalty)
            p = np.asarray([_predict(model, row) for row in x_tune])
            scored.append((float(np.mean((p - y_tune) ** 2)), -penalty))
        penalty = -min(scored)[1]
        model = _fit(*_training_arrays(fit + tune, features), penalty)
        x_cal, y_cal = _training_arrays(calibration, features)
        logits = np.asarray([[_logit(_predict(model, row))] for row in x_cal])
        calibrator = _fit(logits, y_cal, 1.) if np.std(logits) >= 1e-8 else None
        if calibrator is not None and calibrator[2][1] <= 0:
            calibrator = None
        models[name] = (model, calibrator, float(np.mean(y_cal)), penalty)
    return models


def _compare(rows, candidates, assessment_start):
    required = {feature for features in candidates.values() for feature in features}
    eligible = [row for row in rows if row["y"] is not None and row["label_at"] < DEVELOPMENT_END
                and required <= row["features"].keys()]
    labels, probabilities, folds, directions = [], {}, [], []
    results = []
    for index in range(4):
        start = assessment_start + timedelta(days=index / 2)
        end = min(start + timedelta(hours=12), DEVELOPMENT_END)
        train = [row for row in eligible if row["decision_at"] < start and row["label_at"] < start]
        test = [row for row in eligible if start <= row["decision_at"] < end]
        blocks = _nested_blocks(train)
        info = {"start_utc": start.isoformat(), "train": len(train), "eligible": len(test), "scored": 0}
        folds.append(info)
        if not blocks or not test:
            continue
        fitted = _models(blocks, candidates)
        info["scored"] = len(test)
        info["penalties"] = {name: values[-1] for name, values in fitted.items()}
        volatility_split = float(np.median([row["features"]["volatility"] for row in train]))
        for row in test:
            values = {"historical_base_rate": sum(item["y"] for item in train) / len(train)}
            for name, (model, calibrator, base_rate, _) in fitted.items():
                raw = _predict(model, [row["features"][field] for field in candidates[name]])
                values[name + "_raw"] = raw
                values[name] = _predict(calibrator, [_logit(raw)]) if calibrator is not None else base_rate
            values["equal_weight_calibrated"] = sum(values[name] for name in candidates) / len(candidates)
            for name, value in values.items():
                probabilities.setdefault(name, []).append(value)
            labels.append(row["y"])
            directions.append(row["features"]["return_5m"] >= 0)
            results.append((row["decision_at"], "high" if row["features"]["volatility"] >= volatility_split else "low"))
    opportunities = sum(row["decision_at"] >= assessment_start for row in rows)
    metrics = {}
    for name, values in probabilities.items():
        summary = _metrics(values, labels, THRESHOLD)
        summary["development_coverage_frontier"] = {}
        for threshold in DEVELOPMENT_THRESHOLDS:
            gated = summary if threshold == THRESHOLD else _metrics(values, labels, threshold)
            summary["development_coverage_frontier"][str(threshold)] = {
                key: gated[key] for key in ("correct", "wrong", "wait", "accuracy", "accuracy_ci95", "coverage")
            }
            summary["development_coverage_frontier"][str(threshold)]["coverage_all_assessment_openings"] = (
                gated["correct"] + gated["wrong"]
            ) / opportunities
        groups = {"volatility": [group for _, group in results],
                  "utc_day": [stamp.date().isoformat() for stamp, _ in results],
                  "against_recent_momentum": [str((p >= .5) != momentum) for p, momentum in zip(values, directions)]}
        summary["groups"] = {}
        for field, assignments in groups.items():
            summary["groups"][field] = {}
            for group in sorted(set(assignments)):
                indices = [i for i, value in enumerate(assignments) if value == group]
                summary["groups"][field][group] = _metrics([values[i] for i in indices],
                                                            [labels[i] for i in indices], THRESHOLD)
        summary["coverage_all_assessment_openings"] = (summary["correct"] + summary["wrong"]) / opportunities
        metrics[name] = summary
    paired = {}
    if metrics:
        for comparator in ("historical_base_rate", "normalized"):
            paired[comparator] = {}
            for name, summary in metrics.items():
                if name != comparator:
                    paired[comparator][name] = {
                        "n": len(labels),
                        "brier_difference": summary["brier"] - metrics[comparator]["brier"],
                        "auc_difference": summary["auc"] - metrics[comparator]["auc"] if summary["auc"] is not None else None,
                    }
    return {"folds": folds, "assessment_openings": opportunities, "matched_scored_openings": len(labels),
            "unscored_openings": opportunities - len(labels), "metrics": metrics, "matched_skill_deltas": paired}


def evaluate(rows):
    start = DEVELOPMENT_END - timedelta(days=2)
    candle_candidates = {name: features for name, features in FEATURES.items() if name != "top_of_book"}
    counts = {"openings": len(rows), "up": sum(row["y"] == 1 for row in rows),
              "down": sum(row["y"] == 0 for row in rows),
              "flat": sum(row["y"] is None and row["label_at"] is not None for row in rows),
              "missing_label": sum(row["label_at"] is None for row in rows),
              "missing_complete_candle_window": sum(not row["features"] for row in rows),
              "missing_matched_candle_and_quote_inputs": sum(
                  "cross_venue_mid" not in row["features"] for row in rows)}
    candle = _compare(rows, candle_candidates, start)
    quote = _compare(rows, FEATURES, start)
    status = "RESEARCH_ONLY" if candle["matched_scored_openings"] else "INSUFFICIENT_DATA"
    return {"status": status, "threshold": THRESHOLD, "penalty_grid": PENALTIES, "features": FEATURES,
            "development_threshold_grid": DEVELOPMENT_THRESHOLDS,
            "development_counts": counts,
            "candle_comparison": candle, "matched_quote_ablation": quote}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--protected", type=Path, required=True)
    parser.add_argument("--protected-sha256", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    rows = load_export(args.export, args.manifest_sha256, args.protected, args.protected_sha256)
    report = evaluate(rows)
    report.update(manifest_sha256=args.manifest_sha256, protected_sha256=args.protected_sha256)
    with args.out.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
        handle.write("\n")
    return 0 if report["status"] == "RESEARCH_ONLY" else 2


if __name__ == "__main__":
    raise SystemExit(main())
