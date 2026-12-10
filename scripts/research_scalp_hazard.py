"""Development-only competing-risk forecasts for a delayed executable +3-cent exit."""
import argparse
from bisect import bisect_left, bisect_right
from collections import Counter
import json
from statistics import median
from time import perf_counter

import numpy as np

import research_contract_price as contract
import research_scalp as sc
from research_scalp3_tpx import markets
from research_scalp_execution_audit import first_order_quote, fresh_quote_rows, opening_time, price
from research_xex import cluster_ci

HORIZONS = (120, 180, 240, 300)
STEP, DEADLINE, MIN_MARKETS, MAX_RECEIPT_GAP = 30, 300, 10, 10
GRID = np.arange(STEP, DEADLINE + 1, STEP)
DELAYS = (3, 5, 10, 15)
TARGET, STOP = .03, -.10
NO_EVENT, TARGET_HIT, COMPETING_EXIT = 0, 1, 2


def outcome(rows, times, side, decision, entry, paid, multiplier, delay, *, target_bid=None, stop=STOP):
    """Observe only a contiguous prefix. The event time is the executable exit receipt."""
    end = decision + DEADLINE
    last_receipt = entry
    for i in range(bisect_right(times, entry), bisect_right(times, end + 4)):
        t = times[i]
        bid = price(rows[i], side, t)
        if bid is None:
            continue
        receipt = t - rows[i]["quote_age"]
        if receipt - last_receipt > MAX_RECEIPT_GAP:
            break
        last_receipt = max(last_receipt, receipt)
        if last_receipt >= end:
            return DEADLINE, NO_EVENT
        if t + delay > end:
            continue
        marked_net = sc.exit_net(bid, paid, multiplier)
        target_seen = (bid >= target_bid - 1e-9 if target_bid is not None else marked_net >= TARGET - 1e-9)
        if target_seen or (stop is not None and marked_net <= stop + 1e-9):
            arrival = t + delay
            sold = first_order_quote(rows, times, side, arrival, min(arrival + 5, end))
            if sold is None:
                break
            executed_at, executed_bid = sold
            actual_net = sc.exit_net(executed_bid, paid, multiplier)
            success = target_seen and (executed_bid >= target_bid - 1e-9 if target_bid is not None
                                       else actual_net >= TARGET - 1e-9)
            return (executed_at - decision, TARGET_HIT if success else COMPETING_EXIT)
    return last_receipt - decision, NO_EVENT


def decision_input(market, rows, times, decision, i, side, bid, ask, books, cross, delay, opened):
    behind = bisect_right(times, decision - STEP, hi=i) - 1
    old_bid = price(rows[behind], side, decision - STEP) if behind >= 0 else None
    _, ask_size, _, bid_size = sc.SIDES[side]
    base = [bid, ask, (900 - decision) / 900, float(side == "UP"),
            np.log1p(rows[i][ask_size]), np.log1p(rows[i][bid_size]),
            0 if old_bid is None else bid - old_bid, float(old_bid is None)]
    full = base + contract.vector(
        contract.feature_map(market, rows, times, books, cross, decision, side, DEADLINE, delay)
    ) if books or cross else None
    return {"ticker": market["ticker"], "opened": opened, "decision": decision, "base": base, "full": full}


def opportunities(market, delay, books, cross):
    rows = market["rows"]
    times = [sc.num(row.get("t"), 0, 900) for row in rows]
    if None in times or any(b <= a for a, b in zip(times, times[1:])):
        raise ValueError(f"duplicate or unordered row time in {market['ticker']}")
    multiplier = sc.num(market.get("fee_multiplier"), 0, 10)
    if multiplier is None:
        raise ValueError(f"fee multiplier unavailable in {market['ticker']}")
    opened = opening_time(market)
    feature_rows = fresh_quote_rows(rows) if books or cross else rows
    # Keep the entire window reserved even when a fill misses or the path is
    # censored. This non-overlap calendar is identical for all models.
    for d in range(STEP, 900 - DEADLINE, DEADLINE + STEP):
        i = bisect_right(times, d) - 1
        if i < 0:
            continue
        # Choose a side prospectively. The second side cannot replace a later missed fill.
        side_order = ("UP", "DOWN") if d // STEP % 2 else ("DOWN", "UP")
        for side in side_order:
            ask, bid = price(rows[i], side, d, entry=True), price(rows[i], side, d)
            if ask is None or bid is None:
                continue
            arrival = d + delay
            fill = first_order_quote(rows, times, side, arrival, arrival + 5, entry=True)
            context = decision_input(market, feature_rows, times, d, i, side, bid, ask, books, cross, delay, opened)
            yield context, side, ask, fill, multiplier, times
            break


def sample_market(market, delay, books, cross):
    found, counts = [], Counter()
    for context, side, ask, fill, multiplier, times in opportunities(market, delay, books, cross):
        counts["quotes"] += 1
        if fill is None:
            counts["unverified_entry"] += 1
        elif fill[1] > ask + 1e-9:
            counts["missed_entry"] += 1
        else:
            counts["fills"] += 1
            seconds, event = outcome(market["rows"], times, side, context["decision"], *fill, multiplier, delay)
            found.append(dict(context, seconds=seconds, event=event))
    return found, counts


def regime(row):
    bid, ask, _, _, _, _, momentum, missing = row["base"]
    if ask - bid > .03 + 1e-9:
        return "wide_spread"
    if missing:
        return "missing_momentum"
    return "moving" if abs(momentum) >= .03 - 1e-9 else "quiet"


def design_row(row, feature):
    if feature != "regime_full":
        return row[feature]
    # A pooled model plus a regularized increment for moving books. No
    # test-dependent regime selection or equal weighting among engine inputs.
    bucket = regime(row)
    strength = float(bucket == "moving")
    flags = [float(bucket == key) for key in ("wide_spread", "missing_momentum", "moving")]
    return [*row["full"], *flags, *(strength * value for value in row["full"])]


def risk_set(records, feature):
    x, y = [], []
    for row in records:
        event = row["event"]
        values = design_row(row, feature)
        for edge in GRID:
            if row["seconds"] > edge or (row["seconds"] == edge and event == NO_EVENT):
                y.append(NO_EVENT)
            elif event != NO_EVENT:
                y.append(event)
            else:
                break  # A partially unobserved bin has no label.
            x.append([*values, edge / DEADLINE])
            if y[-1] != NO_EVENT:
                break
    return np.asarray(x), np.asarray(y)


def softening(p, temperature):
    z = np.maximum(p, 1e-8) ** (1 / temperature)
    return z / z.sum(axis=-1, keepdims=True)


def cumulative(p):
    survive = np.concatenate((np.ones((*p.shape[:-2], 1)), np.cumprod(p[..., :-1, NO_EVENT], axis=-1)), axis=-1)
    return np.cumsum(survive * p[..., TARGET_HIT], axis=-1)


def target_curve(row, horizons=HORIZONS):
    """Summarize executable target incidence and bin-midpoint time conditional on a hit."""
    curve = np.asarray(row, dtype=float)
    if (curve.shape != GRID.shape or not np.all(np.isfinite(curve))
            or np.any((curve < 0) | (curve > 1 + 1e-12)) or np.any(np.diff(curve) < 0)):
        raise ValueError("invalid cumulative target probabilities")
    mass = np.diff(curve, prepend=0.)
    result = {}
    for h in horizons:
        bins = h // STEP
        probability = curve[bins - 1]
        mean = median_bin = None
        if probability:
            mean = float(mass[:bins] @ (GRID[:bins] - STEP / 2) / probability)
            midpoint_end = int(GRID[np.searchsorted(curve[:bins], probability / 2)])
            median_bin = [midpoint_end - STEP, midpoint_end]
        result[int(h)] = {"target_probability": min(1., float(probability)),
                          "seconds_given_target_hit": mean,
                          "median_hit_bin_seconds": median_bin}
    return result


def target_outcome(row, horizon):
    if row["event"] != NO_EVENT and row["seconds"] <= horizon:
        return int(row["event"] == TARGET_HIT)
    return 0 if row["seconds"] >= horizon else None


def fit_hazard(train, calibration, feature, kind, *, portable=False):
    if any(len({r["ticker"] for r in group}) < MIN_MARKETS for group in (train, calibration)):
        return None
    x, y = risk_set(train, feature)
    cx, cy = risk_set(calibration, feature)
    if set(y) != {0, 1, 2} or set(cy) != {0, 1, 2}:
        return None
    if kind == "time_base":
        per_bin = {t: (np.bincount(y[x[:, -1] == t], minlength=3) + 1) for t in GRID / DEADLINE}
        prediction = lambda rows: np.asarray([per_bin[t] / per_bin[t].sum() for t in rows[:, -1]])
    else:
        from sklearn.ensemble import HistGradientBoostingClassifier
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler

        model = (make_pipeline(StandardScaler(), LogisticRegression(max_iter=500, random_state=9))
                 if kind == "logistic" else HistGradientBoostingClassifier(max_iter=80, max_leaf_nodes=12,
                                                                           l2_regularization=2, random_state=9))
        model.fit(x, y)
        prediction = model.predict_proba
    cp = prediction(cx)
    candidates = (.5, .75, 1., 1.25, 1.5, 2.)
    temperature = min(candidates, key=lambda t: -np.log(softening(cp, t)[np.arange(len(cy)), cy]).mean())

    def forecast(records):
        design = np.asarray([design_row(row, feature) for row in records], dtype=float)
        if design.shape != (len(records), x.shape[1] - 1) or not np.isfinite(design).all():
            raise ValueError("missing or incompatible forecast features")
        bins = np.column_stack((np.repeat(design, len(GRID), axis=0), np.tile(GRID / DEADLINE, len(records))))
        return cumulative(softening(prediction(bins), temperature).reshape(len(records), len(GRID), 3))

    metadata = {"temperature": temperature, "train_risk_bins": len(y), "calibration_risk_bins": len(cy)}
    if portable:
        if kind != "logistic" or model.classes_.tolist() != [NO_EVENT, TARGET_HIT, COMPETING_EXIT]:
            raise ValueError("only fixed-class logistic hazards are portable")
        scaler, logistic = [step for _, step in model.steps]
        weights = logistic.coef_ / scaler.scale_
        offset = logistic.intercept_ - weights @ scaler.mean_
        metadata["affine"] = {"weights": weights.tolist(), "offset": offset.tolist()}
    return forecast, metadata


def benchmark(train, calibration, test, feature, kind):
    if len({r["ticker"] for r in test}) < MIN_MARKETS:
        return None
    if (fitted := fit_hazard(train, calibration, feature, kind)) is None:
        return None
    forecast, metadata = fitted
    start = perf_counter()
    probabilities = forecast(test)
    elapsed = perf_counter() - start
    single = []
    for _ in range(7):
        start = perf_counter()
        one = forecast(test[:1])[0]
        json.dumps(target_curve(one), allow_nan=False, separators=(",", ":"))
        single.append(perf_counter() - start)
    return probabilities, {**metadata,
                           "inference_seconds": elapsed, "test_forecasts": len(test),
                           "single_forecast_and_json_ms_median": median(single) * 1000}


def feature_coverage(records):
    """Count observed values from the model's missing flags, including genuine zeros."""
    expected = len(contract.INPUTS)
    observed = np.zeros(expected, dtype=int)
    complete_vectors = 0
    for record in records:
        if record["full"] is None:
            continue
        indicators = record["full"][len(record["base"]) + expected:]
        if len(indicators) != expected:
            continue
        complete_vectors += 1
        observed += np.asarray(indicators) == 0
    return {"records": len(records), "compatible_vectors": complete_vectors,
            "observed_counts": dict(zip(contract.INPUTS, observed.tolist()))}


def evaluate(splits):
    train, calibration, test = splits
    methods = [("time_base", "base", "time_base"), ("kalshi_logistic", "base", "logistic"),
               ("kalshi_boosted", "base", "boosted")]
    if all(row["full"] is not None for group in splits for row in group):
        methods += [("multi_engine_logistic", "full", "logistic"), ("multi_engine_boosted", "full", "boosted"),
                    ("regime_weighted_logistic", "regime_full", "logistic")]
    outputs, predictions = {}, {}
    for name, feature, kind in methods:
        if (result := benchmark(train, calibration, test, feature, kind)) is not None:
            predictions[name], outputs[name] = result
    for name, matrix in predictions.items():
        report = outputs[name]["horizons"] = {}
        for h in HORIZONS:
            i = h // STEP - 1
            rows = [(j, y) for j, row in enumerate(test) if (y := target_outcome(row, h)) is not None]
            p = [float(matrix[j, i]) for j, _ in rows]
            y = [label for _, label in rows]
            paired = {}
            if "kalshi_logistic" in predictions:
                for (j, actual), prob in zip(rows, p):
                    bucket = paired.setdefault(test[j]["ticker"], [0., 0])
                    base = predictions["kalshi_logistic"][j, i]
                    bucket[0] += float((prob - actual)**2 - (base - actual)**2)
                    bucket[1] += 1
            known_positions = {j for j, _ in rows}
            known_loss = sum((a - b)**2 for a, b in zip(p, y))
            unknown = [float(matrix[j, i]) for j in range(len(test)) if j not in known_positions]
            thresholds = {}
            for threshold in (.55, .70, .80, .90, .97):
                calls = [(prob, actual) for prob, actual in zip(p, y) if prob >= threshold]
                correct = sum(actual for _, actual in calls)
                thresholds[str(threshold)] = {"correct": correct, "wrong": len(calls) - correct,
                    "accuracy": correct / len(calls) if calls else None,
                    "coverage_among_verifiable": len(calls) / len(rows) if rows else None,
                    "issued_with_censored_result": sum(prob >= threshold for prob in unknown)}
            groups = {}
            for (j, actual), probability in zip(rows, p):
                bucket = groups.setdefault(regime(test[j]), [0., 0])
                bucket[0] += (probability - actual)**2
                bucket[1] += 1
            report[h] = {"regimes": {key: {"verified": count, "brier": loss / count}
                                      for key, (loss, count) in sorted(groups.items())},
                         "confidence_thresholds": thresholds, "verified": len(rows), "censored": len(test) - len(rows),
                         "markets": len({test[j]["ticker"] for j, _ in rows}), "target_events": sum(y),
                         "brier": known_loss / len(rows) if rows else None,
                         "all_entry_brier_bounds": [
                             (known_loss + sum(op(a*a, (1-a)**2) for a in unknown)) / len(test)
                             for op in (min, max)
                         ],
                         "calibration": contract.reliability(p, y),
                         "brier_delta_vs_kalshi_logistic_ci95_market": cluster_ci(paired)}
    return {"status": "DEVELOPMENT_ONLY" if outputs else "INSUFFICIENT_MARKETS_OR_EVENT_CLASSES",
            "split_markets": [len({r["ticker"] for r in group}) for group in splits], "models": outputs,
            "feature_coverage_simulated_entries": dict(zip(("train", "calibration", "test"),
                                                          map(feature_coverage, splits)))}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--kalshi", nargs="+", required=True)
    ap.add_argument("--books", nargs="*", default=[])
    ap.add_argument("--cross", nargs="*", default=[])
    ap.add_argument("--delay", type=int, choices=DELAYS, required=True)
    args = ap.parse_args()
    boundaries = [contract.epoch(t) for t in (
        contract.TRAIN_START, contract.CALIBRATION_START, contract.TEST_START, contract.TEST_END)]
    books = contract.load_pre_cutoff(args.books, "books", boundaries[-1]) if args.books else {}
    cross = contract.load_pre_cutoff(args.cross, "cross", boundaries[-1]) if args.cross else {}
    splits, totals = [[], [], []], Counter()
    seen = set()
    for m in markets(args.kalshi, contract.TRAIN_START, contract.TEST_END):
        start = opening_time(m)
        part = next((i for i, (lo, hi) in enumerate(zip(boundaries, boundaries[1:]))
                     if lo <= start and start + 900 < hi), None)
        if part is None:
            continue
        if m["ticker"] in seen or start in seen:
            ap.error("duplicate or overlapping market exports")
        seen.update((m["ticker"], start))
        records, counts = sample_market(m, args.delay, books, cross)
        splits[part].extend(records)
        totals.update(counts)
    print(json.dumps(dict(evaluate(splits), delay=args.delay, entry_counts=totals,
                          scope="target success conditional on a one-contract simulated entry"),
                     allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
