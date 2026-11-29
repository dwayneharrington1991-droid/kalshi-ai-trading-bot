"""Research-only opening settlement comparison on strictly causal 180-second spot sequences."""

import argparse
import hashlib
import json
import math
from datetime import timedelta, timezone
from pathlib import Path

import numpy as np

from research_order_flow_value import (
    PROTECTED_PROGRAMS, _fit, _label, _logit, _metrics, _predict, _probability, _ts,
)

STUDY = "opening-sequence-v1"
THRESHOLD = .55
MIN_FIT = 100
MIN_CALIBRATION = 30
MIN_ASSESSMENT = 30
FREEZES = PROTECTED_PROGRAMS | {"OF3", "IND1", "CAND2", "FX1", "FX2", "MK1", "LOCK2"}
BENCHMARKS = {"AI1", "AI2", "COMBINED", "IND1", "GBX1", "KALSHI"}
FILTERS = (
    np.ones(5) / 5,
    np.ones(15) / 15,
    np.r_[-np.ones(5), np.ones(5)] / 5,
    np.r_[-np.ones(15), np.ones(15)] / 15,
)


def _price(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError("invalid USD spot price")
    return math.log(value)


def log_path(ticks, opening):
    """Take one fresh as-of spot observation per second, with no interpolation."""
    eligible, seen = [], {}
    start = opening - timedelta(seconds=182)
    for tick in ticks:
        receipt = _ts(tick["received_at"], "spot collector receipt")
        if receipt >= opening:
            continue
        event = _ts(tick["event_at"], "spot exchange event")
        if event > receipt:
            raise ValueError("spot event follows its receipt")
        event_id = tick["event_id"]
        if not isinstance(event_id, str) or not event_id or event_id.strip() != event_id:
            raise ValueError("spot event identity is required")
        value = _price(tick["price"])
        fingerprint = event, value
        if seen.setdefault(event_id, fingerprint) != fingerprint:
            raise ValueError("conflicting duplicate spot event")
        if event >= start:
            eligible.append((receipt, event, value))
    eligible.sort()
    latest_event = None
    latest_price = None
    position = 0
    path = []
    for offset in range(180, 0, -1):
        as_of = opening - timedelta(seconds=offset)
        while position < len(eligible) and eligible[position][0] <= as_of:
            _, event, value = eligible[position]
            if latest_event == event and latest_price != value:
                raise ValueError("conflicting prices at an exchange event time")
            if latest_event is None or event > latest_event:
                latest_event, latest_price = event, value
            position += 1
        if latest_event is None or (as_of - latest_event).total_seconds() > 2:
            return None
        path.append(latest_price)
    return np.asarray(path)


def _features(path):
    returns = np.diff(path, prepend=path[0])
    summary = np.asarray([*(path[-1] - path[-1 - n] for n in (5, 15, 60, 120, 179)),
                          np.std(returns), np.mean(np.sign(returns[-30:]))])
    filtered = [np.convolve(returns, kernel, mode="full")[:len(returns)] for kernel in FILTERS]
    temporal = np.asarray([stat for channel in filtered for block in np.split(channel, 6)
                           for stat in (np.mean(block), np.max(np.abs(block)))])
    return {"momentum": summary, "causal_filters": np.r_[summary, temporal],
            "trajectory_neighbors": (path[29::30] - path[0]) / max(np.std(returns), 1e-6)}


def _spec(data):
    raw = json.loads(data)
    if raw["schema"] != STUDY:
        raise ValueError("unknown opening sequence study")
    registered, start, calibration, test, end = (
        _ts(raw[key], key) for key in ("registered_at", "starts_at", "calibrate_at", "test_at", "ends_at")
    )
    if not registered < start < calibration < test < end or any(t.timestamp() % 900 for t in (start, calibration, test, end)):
        raise ValueError("registration must precede aligned and distinct research windows")
    protected_ids, protected_times = set(), set()
    inventories = raw["protected"]
    if not isinstance(inventories, dict) or not FREEZES <= inventories.keys():
        raise ValueError("missing protected market inventories")
    for cohort in inventories.values():
        if not isinstance(cohort, list) or not cohort:
            raise ValueError("each protected study requires its complete market inventory")
        for row in cohort:
            key = _market(row["market_id"])
            at = _ts(row["opens_at"], "protected opening")
            if at.timestamp() % 900:
                raise ValueError("protected opening must align to 15 minutes")
            protected_ids.add(key)
            protected_times.add(at)
    return start, calibration, test, end, protected_ids, protected_times


def _market(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("invalid official market ID")
    return value.strip().upper()


def _benchmark(name, value, opening):
    event = _ts(value["latest_input_at"], "benchmark last input")
    lock = _ts(value["locked_at"], "benchmark lock")
    if not opening - timedelta(seconds=15) <= event <= lock <= opening:
        return None
    probability = _probability(value["p_up"], "benchmark P(UP)")
    if name == "KALSHI":
        return probability, None, None
    inferred = _ts(value["inferred_at"], "benchmark inference") if value.get("inferred_at") else None
    if (inferred is None or not event <= inferred <= lock
            or value.get("reconstructed") is True or value.get("call") not in ("UP", "DOWN", "WAIT")
            or not isinstance(value.get("model_version"), str) or not value["model_version"].strip()):
        return None
    return probability, value["call"], value["model_version"]


def _load(lines, spec, *, complete=False):
    start, _, _, end, protected_ids, protected_times = spec
    ids, openings, rows = set(), set(), []
    for line in lines:
        if not line.strip():
            continue
        raw = json.loads(line)
        market = _market(raw["market_id"])
        opening = _ts(raw["opens_at"], "market opening")
        if market in protected_ids or opening in protected_times:
            raise ValueError("opening sequence record overlaps a protected evaluation")
        if (raw["target"] != "opening_final" or not start <= opening < end or opening.timestamp() % 900
                or market in ids or opening in openings):
            raise ValueError("wrong target, duplicate, or opening outside the registered window")
        ids.add(market)
        openings.add(opening)
        if raw["label"] is None:
            if raw.get("missing_label_reason") not in ("NO_LISTING", "UNSETTLED", "UNVERIFIED", "CONFLICTING"):
                raise ValueError("an unscorable opportunity requires a documented label reason")
            rows.append({"time": opening, "label_at": None, "y": None, "features": {}, "benchmarks": {}})
            continue
        label_at = _ts(raw["label_observed_at"], "settlement receipt")
        if raw["label_origin"] != "official_kalshi" or label_at < opening + timedelta(minutes=15):
            raise ValueError("settlement must be verified and arrive after contract close")
        target = _label(raw["label"])
        features = {}
        spot = raw["coinbase_spot"]
        if spot.get("venue") != "coinbase" or spot.get("product") != "BTC-USD":
            raise ValueError("expected Coinbase BTC-USD spot snapshots")
        path = log_path(spot["ticks"], opening)
        if path is not None:
            features = _features(path)
            others = []
            for asset in ("ETH", "SOL"):
                cross = raw.get("cross_assets", {}).get(asset)
                if cross is None or cross.get("venue") != "coinbase" or cross.get("product") != f"{asset}-USD":
                    break
                asset_path = log_path(cross["ticks"], opening)
                if asset_path is None:
                    break
                relative = asset_path - path
                others.extend(relative[-1] - relative[-1 - n] for n in (5, 30, 120))
                others.append(np.std(np.diff(relative)))
            if len(others) == 8:
                features["cross_asset"] = np.r_[features["causal_filters"], others]
        benchmarks = {name: value for name, report in raw.get("benchmarks", {}).items()
                      if name in BENCHMARKS and (value := _benchmark(name, report, opening)) is not None}
        rows.append({"time": opening, "label_at": label_at, "y": target, "features": features,
                     "benchmarks": benchmarks})
    if complete:
        expected = start
        while expected < end:
            if expected not in openings and expected not in protected_times:
                raise ValueError(f"missing quarter-hour opportunity {expected.isoformat()}")
            expected += timedelta(minutes=15)
    return sorted(rows, key=lambda row: row["time"])


def _arrays(rows, key):
    return np.asarray([row["features"][key] for row in rows]), np.asarray([row["y"] for row in rows], dtype=float)


def _model(fit, key):
    x, y = _arrays(fit, key)
    if key != "trajectory_neighbors":
        model = _fit(x, y, l2=20.)
        return lambda row: _predict(model, row["features"][key])
    scale = np.maximum(np.std(x, axis=0), 1e-6)

    def predict(row):
        distance = np.linalg.norm((x - row["features"][key]) / scale, axis=1)
        nearest = np.argsort(distance, kind="stable")[:15]
        weights = 1 / (1 + distance[nearest])
        return float((1 + weights @ y[nearest]) / (2 + sum(weights)))

    return predict


def _calibrate(predict, calibration):
    values = np.asarray([[_logit(predict(row))] for row in calibration])
    labels = np.asarray([row["y"] for row in calibration], dtype=float)
    if np.std(values) >= 1e-8:
        model = _fit(values, labels, l2=1.)
        if model[2][1] > 0:
            return lambda row: _predict(model, [_logit(predict(row))])
    rate = float(np.mean(labels))
    return lambda _: rate


def _disagreement(a, b, labels):
    a, b = np.asarray(a), np.asarray(b)
    labels = np.asarray(labels)
    err_a, err_b = (a >= .50) != labels, (b >= .50) != labels
    diff = err_a != err_b
    n = int(np.count_nonzero(diff))
    return {"direction_disagreements": n, "first_correct_when_disagree": int(np.sum(diff & ~err_a)),
            "second_correct_when_disagree": int(np.sum(diff & ~err_b)),
            "all_opportunity_error_correlation": (float(np.corrcoef(err_a, err_b)[0, 1])
                                                  if np.std(err_a) and np.std(err_b) else None)}


def _blocks_ok(fit, cal, assessment):
    return all(len(group) >= minimum and len({r["y"] for r in group}) == 2
               for group, minimum in ((fit, MIN_FIT), (cal, MIN_CALIBRATION), (assessment, MIN_ASSESSMENT)))


def _brier_difference(probability, control, rows):
    labels = np.asarray([r["y"] for r in rows])
    loss = (np.asarray(probability) - labels) ** 2 - (np.asarray(control) - labels) ** 2
    days = {}
    for row, error in zip(rows, loss):
        day = row["time"].astimezone(timezone.utc).date()
        days.setdefault(day, []).append(error)
    result = {"n": len(loss), "days": len(days), "difference": float(np.mean(loss)), "block_bootstrap_ci95": None}
    if len(days) >= 5:
        rng = np.random.default_rng(6102)
        sample = rng.integers(len(days), size=(2000, len(days)))
        sums = np.asarray([sum(errors) for errors in days.values()])
        counts = np.asarray([len(errors) for errors in days.values()])
        result["block_bootstrap_ci95"] = np.quantile(sums[sample].sum(axis=1) / counts[sample].sum(axis=1),
                                                    [.025, .975]).tolist()
    return result


def _cross_asset_ablation(fit, cal, assessment):
    fit, cal, assessment = ([r for r in group if "cross_asset" in r["features"]] for group in (fit, cal, assessment))
    report = {"status": "INSUFFICIENT_DATA", "fit": len(fit), "calibration": len(cal), "test": len(assessment)}
    if not _blocks_ok(fit, cal, assessment):
        return report
    labels = [r["y"] for r in assessment]
    models = {name: _calibrate(_model(fit, name), cal) for name in ("causal_filters", "cross_asset")}
    p = {name: [model(r) for r in assessment] for name, model in models.items()}
    return {**report, "status": "RESEARCH_ONLY",
            "metrics": {name: _metrics(values, labels, THRESHOLD) for name, values in p.items()},
            "paired_brier": _brier_difference(p["cross_asset"], p["causal_filters"], assessment)}


def evaluate(rows, spec):
    _, calibration, test, _, _, _ = spec
    fit = [r for r in rows if r["time"] < calibration and r["features"] and r["label_at"] < calibration]
    cal = [r for r in rows if calibration <= r["time"] < test and r["features"] and r["label_at"] < test]
    opportunities = [r for r in rows if r["time"] >= test]
    assessment = [r for r in opportunities if r["features"]]
    counts = {"fit": len(fit), "calibration": len(cal), "test": len(assessment),
              "test_opportunities": len(opportunities),
              "test_missing_label": sum(r["y"] is None for r in opportunities),
              "test_missing_sequence": sum(r["y"] is not None and not r["features"] for r in opportunities)}
    output = {"schema": STUDY, "status": "INSUFFICIENT_DATA", "counts": counts, "threshold": THRESHOLD}
    if not _blocks_ok(fit, cal, assessment):
        return output
    names = ("momentum", "causal_filters", "trajectory_neighbors")
    models = {name: _calibrate(_model(fit, name), cal) for name in names}
    labels = [r["y"] for r in assessment]
    probabilities = {name: [model(r) for r in assessment] for name, model in models.items()}
    probabilities["fit_base_rate"] = [float(np.mean([r["y"] for r in fit]))] * len(labels)
    temporal, neighbors = (np.asarray(probabilities[name]) for name in names[1:])
    combined = (temporal + neighbors) / 2
    # Agreement gate is fixed in advance. Score the probability on every matched
    # row and abstain unless both members independently clear the same direction.
    up = (temporal >= THRESHOLD) & (neighbors >= THRESHOLD)
    down = (temporal <= .45) & (neighbors <= .45)
    calls = np.where(up, "UP", np.where(down, "DOWN", "WAIT"))
    probabilities["fixed_average"] = combined.tolist()
    metrics = {name: _metrics(p, labels, THRESHOLD) for name, p in probabilities.items()}
    metrics["consensus"] = _metrics(combined, labels, THRESHOLD, recorded_calls=calls)
    for m in metrics.values():
        m["coverage_all_opportunities"] = (m["correct"] + m["wrong"]) / len(opportunities)
    comparisons = {}
    for benchmark in sorted(BENCHMARKS):
        matched = [i for i, row in enumerate(assessment) if benchmark in row["benchmarks"]]
        if not matched:
            continue
        outcomes = [labels[i] for i in matched]
        evidence = [assessment[i]["benchmarks"][benchmark] for i in matched]
        values, displayed, versions = zip(*evidence)
        comparisons[benchmark] = {
            "matched": len(matched), "model_versions": sorted({version for version in versions if version is not None}),
            "market_or_incumbent_probability": _metrics(values, outcomes, THRESHOLD,
                                                         None if benchmark == "KALSHI" else displayed),
            "models": {name: _metrics([p[i] for i in matched], outcomes, THRESHOLD)
                       for name, p in probabilities.items()},
            "paired_brier": {name: _brier_difference([p[i] for i in matched], values,
                                                    [assessment[i] for i in matched])
                             for name, p in probabilities.items()},
        }
        comparisons[benchmark]["models"]["consensus"] = _metrics(
            combined[matched], outcomes, THRESHOLD, recorded_calls=calls[matched])
    return {**output, "status": "RESEARCH_ONLY", "metrics": metrics, "matched_benchmarks": comparisons,
            "paired_brier_vs_momentum": {name: _brier_difference(p, probabilities["momentum"], assessment)
                                         for name, p in probabilities.items() if name != "momentum"},
            "cross_asset_ablation": _cross_asset_ablation(fit, cal, assessment),
            "independent_model_disagreement": _disagreement(temporal, neighbors, labels)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--records", type=Path, required=True)
    parser.add_argument("--records-sha256", required=True)
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--spec-sha256", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    spec_bytes = args.spec.read_bytes()
    if hashlib.sha256(spec_bytes).hexdigest() != args.spec_sha256:
        raise ValueError("registered spec SHA-256 mismatch")
    spec = _spec(spec_bytes)
    with args.records.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != args.records_sha256:
            raise ValueError("records SHA-256 mismatch")
        source.seek(0)
        digest = hashlib.sha256()

        def verified_lines():
            for line in source:
                digest.update(line)
                yield line

        rows = _load(verified_lines(), spec, complete=True)
        if digest.hexdigest() != args.records_sha256:
            raise ValueError("records changed while being read")
    result = evaluate(rows, spec)
    result.update(records_sha256=args.records_sha256, spec_sha256=args.spec_sha256)
    with args.out.open("x", encoding="utf-8") as handle:
        json.dump(result, handle, allow_nan=False, indent=2)
        handle.write("\n")
    return 0 if result["status"] == "RESEARCH_ONLY" else 2


if __name__ == "__main__":
    raise SystemExit(main())
