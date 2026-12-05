"""Causal contract-price forecasts and execution replay (research only; no alerts or orders).

Uses only markets opening 2026-12-01 through the pre-registered XEX-TOX start at
2026-12-02 03:30Z. Every 30 s it samples both contracts (no cooldown). A 5/10 s manual
reaction delay is applied to both entry and exit, with size-qualified executable quotes.
Fixed-horizon exits are compared with net-target-triggered exits; missing exits use the
first later executable bid, then settlement, then a conservative full-loss fallback.

The evaluator separates train, probability-calibration and final validation markets.
Quantile models forecast entry ask, future bid, maximum favorable/adverse net movement,
and conditional time to a +3c net target. Binary models forecast profit and +1/+3/+5c
target hits. All profitability summaries include missed entries as zero-net opportunities
and unresolved exits as losses. This historical development report is not prospective
performance and is not a trading signal.
"""
import argparse
import csv
import gzip
import json
import math
import sys
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_scalp as sc  # noqa: E402
import research_xex as rx  # noqa: E402
import research_xex_frozen as frozen  # noqa: E402
import research_master as master  # noqa: E402
from research_scalp3_tpx import markets  # noqa: E402
from research_scalp_execution_audit import first_order_quote, fresh_quote_rows, price  # noqa: E402

TRAIN_START = "2026-12-01T00:00:00+00:00"
CALIBRATION_START = "2026-12-01T16:00:00+00:00"
TEST_START = "2026-12-02T00:00:00+00:00"
TEST_END = "2026-12-02T03:30:00+00:00"
HORIZONS = (30, 60, 90, 120, 180, 240, 300)
DELAYS = (5, 10)
TARGETS = (0.01, 0.03, 0.05)
QUANTILES = (0.1, 0.5, 0.9)
ANCHORED_QUANTILES = QUANTILES
STEP_S = 30
MAX_MISSING_EXIT_LOSS = "full_loss"

FEATURES = tuple(dict.fromkeys(
    name for group in ("BASE", "COINBASE", "KRAKEN", "FLOW", "ALTS", "CANDLES", "LAG",
                       "KMICRO", "TOXICITY", "CHART2", "DEPTH2", "REGIME", "ANTICIP")
    for name in rx.GROUPS[group]
))
EXTRA_FEATURES = ("decision_bid", "decision_ask", "decision_spread", "decision_mid",
                  "seconds_left", "horizon_s", "delay_s")
INPUTS = FEATURES + EXTRA_FEATURES


def epoch(value):
    dt = datetime.fromisoformat(value)
    if dt.utcoffset() is None:
        raise ValueError("market timestamps must include a UTC offset")
    return dt.timestamp()


def load_pre_cutoff(paths, kind, cutoff):
    """Load exchange series without parsing price/size fields at or after the protected cutoff."""
    series = {}
    for path in paths:
        with gzip.open(path, "rt", newline="") as handle:
            for row in csv.DictReader(handle):
                try:
                    ts = float(row["ts"] if kind == "books" else row["received_ts"])
                except (KeyError, TypeError, ValueError):
                    continue
                if not math.isfinite(ts) or ts >= cutoff:
                    continue
                if kind == "books":
                    if row.get("status") != "LIVE":
                        continue
                    for key in ("mid", "cvd", "imb_010", "imb_025", "spread", "buy_1s", "sell_1s",
                                "top_bid_wall", "top_ask_wall", "bid_025", "ask_025"):
                        try:
                            value = float(row[key])
                        except (KeyError, TypeError, ValueError):
                            continue
                        if not math.isfinite(value) or (key == "mid" and value <= 0):
                            continue
                        item = series.setdefault((row["venue"], key), rx.Series())
                        item.t.append(ts)
                        item.v.append(value)
                else:
                    try:
                        price = float(row["price"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if not math.isfinite(price) or price <= 0:
                        continue
                    item = series.setdefault(row["product"], rx.Series())
                    item.t.append(ts)
                    item.v.append(price)
    for item in series.values():
        order = np.argsort(item.t)
        item.t = [item.t[i] for i in order]
        item.v = [item.v[i] for i in order]
    return series


def feature_map(market, rows, times, books, cross, decision, side, horizon, delay, base=None):
    opened = sc.epoch(market["opens_at"])
    features = dict(base) if base is not None else rx.features(
        opened + decision, side, rows, times, decision, books, cross
    )
    i = sc.last_at_or_before(times, decision)
    row = rows[i]
    ask_k, _, bid_k, _ = sc.SIDES[side]
    bid, ask = row.get(bid_k), row.get(ask_k)
    features.update({
        "decision_bid": bid,
        "decision_ask": ask,
        "decision_spread": ask - bid if bid is not None and ask is not None else None,
        "decision_mid": (ask + bid) / 2 if bid is not None and ask is not None else None,
        "seconds_left": 900.0 - decision,
        "horizon_s": float(horizon),
        "delay_s": float(delay),
    })
    return features


def vector(features):
    values, missing = [], []
    for key in INPUTS:
        value = features.get(key)
        valid = isinstance(value, (int, float)) and math.isfinite(value)
        values.append(float(value) if valid else 0.0)
        missing.append(0.0 if valid else 1.0)
    return values + missing


def execution_outcome(rows, times, outcome, multiplier, decision, side, horizon, delay):
    signal_i = sc.last_at_or_before(times, decision)
    signal_ask = price(rows[signal_i], side, decision, entry=True) if signal_i >= 0 else None
    close = 899.0
    entry_quote = first_order_quote(rows, times, side, decision + delay,
                                    min(decision + delay + sc.FILL_WINDOW_S, close), entry=True)
    if signal_ask is None or entry_quote is None or entry_quote[1] > signal_ask + 1e-9:
        return {"filled": False, "entry": None, "future_bid": None, "future_observed": False,
                "net": 0.0, "net_reason": "missed_entry_zero", "mfe": None, "mae": None,
                "target_hits": {str(t): False for t in TARGETS}, "time_to_3c": None,
                "path_observed": False, "unresolved_exit": False,
                "adaptive_exits": {str(t): {"net": 0.0, "reason": "missed_entry_zero"} for t in TARGETS}}

    entry_time, entry = entry_quote
    target_time = entry_time + horizon

    def exit_quotes(trigger_time):
        earliest = trigger_time + delay
        latest = earliest + sc.FILL_WINDOW_S
        timely = first_order_quote(rows, times, side, earliest, min(latest, close))
        late = first_order_quote(rows, times, side, latest + .001, close) if timely is None else None
        return timely, late

    timely, late = exit_quotes(target_time)
    path_exit = timely or late
    path_end = path_exit[0] if path_exit is not None else target_time
    path = []
    first_hit = {target: None for target in TARGETS}
    for j in range(bisect_right(times, entry_time), len(rows)):
        if times[j] > min(path_end, close):
            break
        bid = price(rows[j], side, times[j])
        if bid is None:
            continue
        net = sc.exit_net(bid, entry, multiplier)
        path.append((times[j], net))
        if times[j] <= target_time:
            for target in TARGETS:
                if first_hit[target] is None and net >= target - 1e-9:
                    first_hit[target] = times[j]

    def settle_exit(on_time, delayed):
        if on_time is not None:
            return sc.exit_net(on_time[1], entry, multiplier), "executable_bid", False
        if delayed is not None:
            return sc.exit_net(delayed[1], entry, multiplier), "later_bid", False
        settlement = sc.settle_net(outcome, side, entry, multiplier)
        if settlement is None:
            return -entry - sc.fee(entry, 1, multiplier), MAX_MISSING_EXIT_LOSS, True
        return settlement, "settlement_no_bid", False

    net, net_reason, unresolved = settle_exit(timely, late)
    future_bid = timely[1] if timely is not None else None
    if path:
        mfe = max(value for _, value in path)
        mae = min(value for _, value in path)
    else:
        mfe = mae = -entry - sc.fee(entry, 1, multiplier)

    adaptive_exits = {}
    hit_times = {}
    for target in TARGETS:
        trigger = first_hit[target]
        if trigger is None:
            adaptive_exits[str(target)] = {"net": net, "reason": f"max_hold_{horizon}s"}
        else:
            exit_quote, late_quote = exit_quotes(trigger)
            adaptive_net, adaptive_reason, _ = settle_exit(exit_quote, late_quote)
            adaptive_exits[str(target)] = {"net": adaptive_net, "reason": adaptive_reason}
            if exit_quote is not None and adaptive_net >= target - 1e-9:
                hit_times[target] = exit_quote[0] - entry_time

    return {
        "filled": True, "entry": entry, "entry_time": entry_time,
        "future_bid": future_bid, "future_observed": timely is not None,
        "net": net, "net_reason": net_reason, "mfe": mfe, "mae": mae,
        "target_hits": {str(t): t in hit_times for t in TARGETS},
        "time_to_3c": hit_times.get(0.03),
        "path_observed": bool(path), "unresolved_exit": unresolved, "adaptive_exits": adaptive_exits,
    }


def make_samples(paths, books, cross):
    records = []
    cutoff = epoch(TEST_END)
    for market in markets(paths, TRAIN_START, TEST_END):
        rows = market["rows"]
        if len(rows) < 100:
            continue
        times = [sc.num(r.get("t"), 0, 900) for r in rows]
        if None in times or any(a >= b for a, b in zip(times, times[1:])):
            raise ValueError(f"invalid or duplicated timestamps in {market['ticker']}")
        opened = epoch(market["opens_at"])
        multiplier = sc.num(market.get("fee_multiplier"), 0, 10)
        if multiplier is None:
            raise ValueError(f"unverified fees in {market['ticker']}")
        feature_rows = fresh_quote_rows(rows)
        for decision in range(30, 871, STEP_S):
            i = sc.last_at_or_before(times, decision)
            if i < 0:
                continue
            for side in sc.SIDES:
                row = rows[i]
                if price(row, side, decision) is None or price(row, side, decision, entry=True) is None:
                    continue
                base_features = rx.features(opened + decision, side, feature_rows, times, decision, books, cross)
                for delay in DELAYS:
                    for horizon in HORIZONS:
                        if decision + delay + horizon + 4 > 899:
                            continue
                        outcome = execution_outcome(rows, times, market.get("outcome"), multiplier,
                                                    decision, side, horizon, delay)
                        features = feature_map(market, feature_rows, times, books, cross,
                                               decision, side, horizon, delay, base_features)
                        records.append({
                            "ticker": market["ticker"], "opened": opened, "decision": decision,
                            "side": side, "delay": delay, "horizon": horizon, "fee_multiplier": multiplier,
                            "x": vector(features), **outcome,
                        })
    if any(record["opened"] >= cutoff for record in records):
        raise ValueError("sample builder crossed the protected prospective cutoff")
    return records


def design(records):
    return np.asarray([r["x"] for r in records], dtype=np.float64)


def fit_quantile(X, y, quantile, epochs=120, batch_size=512, learning_rate=0.015, seed=13, *, portable=False):
    """Small minibatch linear quantile regressor; all scaling statistics come from the training slice."""
    mean = X.mean(axis=0)
    scale = X.std(axis=0)
    scale[scale < 1e-8] = 1.0
    Z = np.column_stack(((X - mean) / scale, np.ones(len(X))))
    weights = np.zeros(Z.shape[1], dtype=np.float64)
    m = np.zeros_like(weights)
    v = np.zeros_like(weights)
    rng = np.random.default_rng(seed)
    step = 0
    for _ in range(epochs):
        order = rng.permutation(len(y))
        for start in range(0, len(y), batch_size):
            indices = order[start:start + batch_size]
            xb, yb = Z[indices], y[indices]
            residual = yb - xb @ weights
            grad = -(xb.T @ (quantile - (residual < 0))) / len(indices)
            grad[:-1] += 1e-3 * weights[:-1]
            step += 1
            m = 0.9 * m + 0.1 * grad
            v = 0.999 * v + 0.001 * grad * grad
            mhat = m / (1 - 0.9 ** step)
            vhat = v / (1 - 0.999 ** step)
            weights -= learning_rate * mhat / (np.sqrt(vhat) + 1e-8)

    def predict(values):
        return np.column_stack(((values - mean) / scale, np.ones(len(values)))) @ weights

    if portable:
        affine = weights[:-1] / scale
        return predict, {"weights": affine.tolist(), "offset": float(weights[-1] - affine @ mean)}
    return predict


def pinball(y, prediction, q):
    residual = y - prediction
    return np.maximum(q * residual, (q - 1) * residual)


def bid_bucket(values):
    bid, ask = (values[INPUTS.index(k)] for k in ("decision_bid", "decision_ask"))
    return f"{min(4, int(bid * 5))}|{int(ask - bid > .03 + 1e-9)}"


def fit_bid_change_table(train, *, stratified):
    """Fit empirical bid-change quantiles around a fresh decision bid."""
    bid_index = INPUTS.index("decision_bid")

    changes = defaultdict(list)
    all_changes = []
    for row in train:
        delta = row["future_bid"] - row["x"][bid_index]
        all_changes.append(delta)
        if stratified:
            changes[bid_bucket(row["x"])].append((row["ticker"], delta))
    fallback = np.quantile(all_changes, ANCHORED_QUANTILES)
    tables = {k: np.quantile([x[1] for x in vals], ANCHORED_QUANTILES) for k, vals in changes.items()
              if len(vals) >= 30 and len({x[0] for x in vals}) >= 10}
    return fallback, tables


def anchored_bid_forecast(train, test, *, stratified):
    fallback, tables = fit_bid_change_table(train, stratified=stratified)
    bid_index = INPUTS.index("decision_bid")
    return np.asarray([np.clip(row["x"][bid_index] + tables.get(bid_bucket(row["x"]), fallback), 0., 1.) for row in test])


def anchored_bid_report(train, test):
    actual = np.asarray([r["future_bid"] for r in test])
    naive = np.asarray([r["x"][INPUTS.index("decision_bid")] for r in test])
    report = {}
    for strategy, stratified in (("pooled_bid_change", False), ("price_spread_bid_change", True)):
        p = anchored_bid_forecast(train, test, stratified=stratified)
        error, baseline_error = np.abs(actual - p[:, 1]), np.abs(actual - naive)
        paired = defaultdict(lambda: [0., 0])
        for row, diff in zip(test, error - baseline_error):
            totals = paired[row["ticker"]]
            totals[0] += float(diff)
            totals[1] += 1
        report[strategy] = {"median_mae": float(error.mean()), "persistence_mae": float(baseline_error.mean()),
                            "mae_delta_vs_persistence_ci95_markets": rx.cluster_ci(paired),
                            "market_count": len(paired), "verified": len(actual),
                            "central_80_interval_coverage": float(np.mean((p[:, 0] <= actual) & (actual <= p[:, 2]))),
                            "pinball": {str(q): float(pinball(actual, p[:, i], q).mean())
                                        for i, q in enumerate(ANCHORED_QUANTILES)}}
    return report


def reliability(probabilities, outcomes, bins=10):
    rows = []
    for index in range(bins):
        lower, upper = index / bins, (index + 1) / bins
        selected = [(p, y) for p, y in zip(probabilities, outcomes)
                    if lower <= p < upper or (index == bins - 1 and p == 1)]
        if selected:
            rows.append({"band": f"{lower:.1f}-{upper:.1f}", "n": len(selected),
                         "mean_probability": round(sum(p for p, _ in selected) / len(selected), 4),
                         "observed_rate": round(sum(y for _, y in selected) / len(selected), 4)})
    return rows


def classifier(train, calibration, test, label, seed=0):
    train_y = np.asarray([float(bool(row[label])) for row in train])
    if len(train) < 30 or len(np.unique(train_y)) < 2:
        return {"status": "INSUFFICIENT CLASS VARIATION", "brier": None, "calibration": []}
    model = rx.fit(design(train), train_y, l2=2.0, iters=300)
    cal_y = [float(bool(row[label])) for row in calibration]
    cal_raw = model(design(calibration)) if calibration else np.array([])
    calibrated = len(cal_y) >= 20 and len(set(cal_y)) == 2
    calibrator = master.fit_platt(cal_raw.tolist(), cal_y) if calibrated else lambda p: p
    probabilities = np.asarray([calibrator(float(p)) for p in model(design(test))]) if test else np.array([])
    y = np.asarray([float(bool(row[label])) for row in test])
    return {
        "status": "CALIBRATED" if calibrated else "UNCALIBRATED",
        "n_train": len(train), "n_calibration": len(calibration), "n_test": len(test),
        "brier": round(float(np.mean((probabilities - y) ** 2)), 5) if len(y) else None,
        "base_rate": round(float(y.mean()), 4) if len(y) else None,
        "mean_probability": round(float(probabilities.mean()), 4) if len(y) else None,
        "reliability": reliability(probabilities.tolist(), y.tolist()) if len(y) else [],
    }


def cluster_summary(records):
    per_market = defaultdict(lambda: [0.0, 0, 0, 0])
    for row in records:
        item = per_market[row["ticker"]]
        item[0] += row["net"]
        item[1] += 1
        item[2] += row["filled"]
        item[3] += row["net"] > 0
    ci = rx.cluster_ci({key: value[:2] for key, value in per_market.items()})
    n = len(records)
    totals = defaultdict(float)
    market_opens = {}
    for row in records:
        totals[row["ticker"]] += row["net"]
        market_opens[row["ticker"]] = row.get("opened", 0)
    balance = peak = max_drawdown = 0.0
    for ticker in sorted(totals, key=lambda key: (market_opens[key], key)):
        balance += totals[ticker]
        peak = max(peak, balance)
        max_drawdown = max(max_drawdown, peak - balance)
    return {
        "opportunities": n, "markets": len(per_market),
        "fills": sum(value[2] for value in per_market.values()),
        "missed_entries": n - sum(value[2] for value in per_market.values()),
        "profitable_opportunities_pct": round(sum(value[3] for value in per_market.values()) / n, 4) if n else None,
        "net_per_opportunity_after_fees": round(sum(value[0] for value in per_market.values()) / n, 5) if n else None,
        "net_per_opportunity_ci95_market_clustered": ci,
        "max_drawdown_by_market_order_non_portfolio": round(max_drawdown, 5),
        "drawdown_note": "Aggregated overlapping sampled opportunities; not a realizable portfolio drawdown.",
        "unresolved_exit_count": sum(row["unresolved_exit"] for row in records),
        "horizon_quote_observation_rate": round(sum(row["future_observed"] for row in records) /
                                                  max(1, sum(row["filled"] for row in records)), 4),
        "path_observation_rate": round(sum(row["path_observed"] for row in records) /
                                        max(1, sum(row["filled"] for row in records)), 4),
        "mean_mfe_net_filled": round(float(np.mean([r["mfe"] for r in records if r["filled"]])), 5)
        if any(r["filled"] for r in records) else None,
        "mean_mae_net_filled": round(float(np.mean([r["mae"] for r in records if r["filled"]])), 5)
        if any(r["filled"] for r in records) else None,
    }


def adaptive_exit_summary(records):
    results = {}
    for target in TARGETS:
        key = str(target)
        policy = []
        market_deltas = defaultdict(lambda: [0.0, 0])
        for row in records:
            exit_result = row.get("adaptive_exits", {}).get(key, {"net": row["net"]})
            candidate = dict(row, net=exit_result["net"])
            policy.append(candidate)
            delta = market_deltas[row["ticker"]]
            delta[0] += candidate["net"] - row["net"]
            delta[1] += 1
        summary = cluster_summary(policy)
        summary["delta_vs_fixed_horizon_net_per_opportunity"] = (
            round(sum(value[0] for value in market_deltas.values()) /
                  max(1, sum(value[1] for value in market_deltas.values())), 5)
            if records else None
        )
        summary["delta_vs_fixed_horizon_ci95_market_clustered"] = rx.cluster_ci(market_deltas)
        results[f"target_{int(target * 100)}c_then_max_hold"] = summary
    return results


def evaluate(records, train_end=epoch(CALIBRATION_START), calibration_end=epoch(TEST_START)):
    train_candidates = [r for r in records if r["opened"] < train_end]
    calibration_candidates = [r for r in records if train_end <= r["opened"] < calibration_end]
    train = [r for r in train_candidates if r["opened"] + 900 < train_end]
    calibration = [r for r in calibration_candidates if r["opened"] + 900 < calibration_end]
    test = [r for r in records if calibration_end <= r["opened"] < epoch(TEST_END)]
    if not train or not calibration or not test:
        return {"status": "INSUFFICIENT_CHRONOLOGICAL_DATA",
                "n_train": len(train), "n_calibration": len(calibration), "n_test": len(test),
                "n_purged_train": len(train_candidates) - len(train),
                "n_purged_calibration": len(calibration_candidates) - len(calibration)}

    result = {
        "status": "DEVELOPMENT_VALIDATION_ONLY",
        "split": {"train_before": datetime.fromtimestamp(train_end, timezone.utc).isoformat(),
                  "calibration_before": datetime.fromtimestamp(calibration_end, timezone.utc).isoformat(),
                  "test_before": TEST_END},
        "n_train": len(train), "n_calibration": len(calibration), "n_test": len(test),
        "n_purged_train": len(train_candidates) - len(train),
        "n_purged_calibration": len(calibration_candidates) - len(calibration),
        "split_purge_seconds": 900,
        "metrics": {},
    }

    for delay in DELAYS:
        for horizon in HORIZONS:
            key = f"{delay}s/{horizon}s"
            tr = [r for r in train if r["delay"] == delay and r["horizon"] == horizon]
            ca = [r for r in calibration if r["delay"] == delay and r["horizon"] == horizon]
            te = [r for r in test if r["delay"] == delay and r["horizon"] == horizon]
            summary = cluster_summary(te)
            summary["adaptive_exit_comparison"] = adaptive_exit_summary(te)
            summary["directional_accuracy_future_bid_vs_decision_bid"] = None
            observable = [r for r in te if r["filled"] and r["future_observed"]]
            summary["directional_observations"] = len(observable)
            if observable:
                summary["directional_accuracy_future_bid_vs_decision_bid"] = round(
                    sum(r["future_bid"] > r["x"][INPUTS.index("decision_bid")] for r in observable) /
                    len(observable), 4)
            for label, func in (
                ("profit_probability", lambda r: r["filled"] and r["net"] > 0),
                ("target_1c_probability", lambda r: r["filled"] and r["target_hits"]["0.01"]),
                ("target_3c_probability", lambda r: r["filled"] and r["target_hits"]["0.03"]),
                ("target_5c_probability", lambda r: r["filled"] and r["target_hits"]["0.05"]),
            ):
                for row in tr:
                    row[label] = bool(func(row))
                for row in ca:
                    row[label] = bool(func(row))
                for row in te:
                    row[label] = bool(func(row))
                summary[label] = classifier(tr, ca, te, label)

            for target_name, accessor in (
                ("entry_ask", lambda r: r["entry"] if r["filled"] else None),
                ("future_executable_bid", lambda r: r["future_bid"] if r["filled"] and r["future_observed"] else None),
                ("maximum_favorable_net", lambda r: r["mfe"] if r["filled"] else None),
                ("maximum_adverse_net", lambda r: r["mae"] if r["filled"] else None),
                ("time_to_3c_target", lambda r: r["time_to_3c"] if r["filled"] else None),
            ):
                tr_valid = [r for r in tr if accessor(r) is not None]
                te_valid = [r for r in te if accessor(r) is not None]
                summary.setdefault("regression", {})[target_name] = {
                    "n_train": len(tr_valid), "n_test": len(te_valid),
                    "quantiles": {},
                }
                if len(tr_valid) < 30 or not te_valid:
                    continue
                Xtr, Xte = design(tr_valid), design(te_valid)
                ytr = np.asarray([accessor(r) for r in tr_valid], dtype=np.float64)
                yte = np.asarray([accessor(r) for r in te_valid], dtype=np.float64)
                for q in QUANTILES:
                    model = fit_quantile(Xtr, ytr, q, seed=13 + int(q * 100))
                    pred = model(Xte)
                    qkey = str(q)
                    summary["regression"][target_name]["quantiles"][qkey] = {
                        "pinball": round(float(pinball(yte, pred, q).mean()), 6),
                        "mean_forecast": round(float(pred.mean()), 6),
                    }
                    if q == 0.5:
                        if target_name in ("entry_ask", "future_executable_bid"):
                            pred = np.clip(pred, 0.0001, 0.9999)
                        median_by_key = {
                            (row["ticker"], row["decision"], row["side"]): float(value)
                            for row, value in zip(te_valid, pred)
                        }
                        summary["regression"][target_name]["_median_by_key"] = median_by_key
                        summary["regression"][target_name]["median_mae"] = round(float(np.abs(yte - pred).mean()), 6)
                if target_name == "future_executable_bid" and te_valid:
                    naive = np.asarray([r["x"][INPUTS.index("decision_bid")] for r in te_valid])
                    summary["regression"][target_name]["persistence_median_mae"] = round(
                        float(np.abs(yte - naive).mean()), 6)
                    summary["regression"][target_name]["anchored_candidates"] = anchored_bid_report(tr_valid, te_valid)

            entry_medians = summary["regression"]["entry_ask"].pop("_median_by_key", {})
            exit_medians = summary["regression"]["future_executable_bid"].pop("_median_by_key", {})
            time_medians = summary["regression"]["time_to_3c_target"].pop("_median_by_key", {})
            paired = [r for r in te if r["filled"] and r["future_observed"] and
                      (r["ticker"], r["decision"], r["side"]) in entry_medians and
                      (r["ticker"], r["decision"], r["side"]) in exit_medians]
            forecast_nets = [
                sc.exit_net(exit_medians[(r["ticker"], r["decision"], r["side"])],
                            entry_medians[(r["ticker"], r["decision"], r["side"])], r["fee_multiplier"])
                for r in paired
            ]
            observed_nets = [sc.exit_net(r["future_bid"], r["entry"], r["fee_multiplier"]) for r in paired]
            summary["median_forecast_net_after_fees"] = {
                "n": len(paired),
                "mean_forecast_net": round(float(np.mean(forecast_nets)), 5) if paired else None,
                "mean_observed_net": round(float(np.mean(observed_nets)), 5) if paired else None,
                "forecast_net_mae": round(float(np.mean(np.abs(np.asarray(forecast_nets) -
                                                                np.asarray(observed_nets)))), 5) if paired else None,
            }

            hits = [r for r in te if r["filled"] and r["time_to_3c"] is not None]
            summary["mean_time_to_3c_if_hit_s"] = round(float(np.mean([r["time_to_3c"] for r in hits])), 2) if hits else None
            time_pairs = [(time_medians[(r["ticker"], r["decision"], r["side"])], r["time_to_3c"])
                          for r in hits if (r["ticker"], r["decision"], r["side"]) in time_medians]
            summary["predicted_time_to_3c_if_hit"] = {
                "n": len(time_pairs),
                "mae_seconds": round(float(np.mean([abs(pred - actual) for pred, actual in time_pairs])), 2)
                if time_pairs else None,
                "mean_predicted_seconds": round(float(np.mean([pred for pred, _ in time_pairs])), 2)
                if time_pairs else None,
            }
            summary["target_3c_hit_count"] = len(hits)
            result["metrics"][key] = summary
    return result


def _jsonable(x):
    """JSON needs string keys: tuple keys (e.g. (horizon, delay)) become 'h|d'."""
    if isinstance(x, dict):
        return {("|".join(map(str, k)) if isinstance(k, tuple) else k): _jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    return x


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kalshi", nargs="+", required=True)
    parser.add_argument("--books", nargs="+", required=True)
    parser.add_argument("--cross", nargs="*", default=[])
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    cutoff = epoch(TEST_END)
    books = load_pre_cutoff(args.books, "books", cutoff)
    cross = load_pre_cutoff(args.cross, "cross", cutoff) if args.cross else {}
    records = make_samples(args.kalshi, books, cross)
    report = evaluate(records)
    report["study"] = "contract executable price, target-hit, and profit probability"
    report["period"] = {"market_opens_at_or_after": TRAIN_START, "market_opens_before": TEST_END}
    report["horizons_s"] = list(HORIZONS)
    report["manual_delays_s"] = list(DELAYS)
    report["target_net_cents"] = [int(target * 100) for target in TARGETS]
    report["protection"] = "No market opening at/after the XEX-TOX prospective start was read."
    with open(args.out, "x", encoding="utf-8") as handle:
        json.dump(_jsonable(report), handle, indent=1, allow_nan=False)
        handle.write("\n")
    print(json.dumps({"status": report["status"], "n_train": report.get("n_train"),
                      "n_calibration": report.get("n_calibration"), "n_test": report.get("n_test"),
                      "horizons": len(report.get("metrics", {}))}, indent=1))


if __name__ == "__main__":
    main()
