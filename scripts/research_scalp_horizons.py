"""Evaluate fixed-horizon candidates on explicitly designated, separate markets."""
import argparse
import json
import math
import random
from collections import defaultdict
from statistics import mean

from scalp_horizons import DELAYS, HORIZONS, open_readonly, samples

CLASSES = ("UP", "DOWN", "FLAT")
THRESHOLDS = (.55, .65, .75, .85, .90)


def context(name, row):
    _, side, horizon, momentum, (bid, ask, size, _), btc, _ = row
    if name == "Market base rate":
        return horizon,
    if bid is None or ask is None or size is None:
        return None
    price = min(3, int(bid * 4))
    spread = round(ask - bid, 4) <= .03
    base = (horizon, side, price, spread)
    if name == "Book":
        return base
    base += momentum, size >= 5
    return base if name == "Book plus momentum" else (None if btc is None else (*base, btc))


def fit(name, train):
    buckets = defaultdict(list)
    for row in train:
        result = row[-1]
        if result and result["actual"] is not None:
            key = context(name, row)
            if key is not None:
                buckets[key].append((row[0], result))
    return {key: estimate(bucket, 5) for key, bucket in buckets.items()}


def estimate(bucket, delay):
    # Prespecified symmetric smoothing. No fitted estimate for sparse buckets.
    if len(bucket) < 30 or len({ticker for ticker, _ in bucket}) < 10:
        return None
    bucket = [result for _, result in bucket]
    probs = {c: (sum(r["actual"] == c for r in bucket) + 1) / (len(bucket) + 3) for c in CLASSES}
    execution = [r["paths"][delay] for r in bucket if r["paths"][delay].get("filled") is not None]
    known = [r for r in execution if r.get("net") is not None or r["filled"] is False]
    complete = len(known) == len(bucket) and len(known) >= 30
    return probs, mean(r["bid"] for r in bucket), {
        "fill_probability": mean(r["filled"] for r in execution) if len(execution) >= 30 else None,
        "p_target_before_stop_per_signal": mean(r.get("target", False) for r in known) if complete else None,
        "mean_net_per_signal": mean(r.get("net", 0) for r in known) if complete else None,
    }


def fraction(n, d):
    return n / d if d else None


def wilson(k, n):
    if not n:
        return None
    z, p = 1.96, k / n
    width = z * math.sqrt((p * (1 - p) + z*z / (4*n)) / n)
    center = p + z*z / (2*n)
    return [(center - width) / (1 + z*z/n), (center + width) / (1 + z*z/n)]


def clustered_interval(rows, seed=881):
    """Resample whole markets over a prespecified cohort."""
    grouped = defaultdict(lambda: [0, 0])
    for market, score, count in rows:
        grouped[market][0] += score
        grouped[market][1] += count
    if len(grouped) < 10:
        return None
    groups = list(grouped.values())
    rng = random.Random(seed)
    draws = []
    for _ in range(500):
        selected = rng.choices(groups, k=len(groups))
        total = sum(n for _, n in selected)
        if total:
            draws.append(sum(score for score, _ in selected) / total)
    draws.sort()
    return [draws[int((len(draws) - 1) * p)] for p in (.025, .975)] if draws else None


def brier(p, actual):
    return sum((p[c] - (actual == c))**2 for c in CLASSES)


def execution_metrics(rows, *, markets=None):
    signals = len(rows)
    filled = [r for r in rows if r.get("filled") is True]
    missed = sum(r.get("filled") is False for r in rows)
    exits = [r["net"] for r in filled if r.get("net") is not None]
    complete = len(exits) + missed == signals
    level = peak = drawdown = 0
    for value in exits:
        level += value
        peak = max(level, peak)
        drawdown = max(drawdown, peak - level)
    interval = None
    if complete and markets is not None:
        interval = clustered_interval((ticker, r.get("net", 0), 1) for ticker, r in zip(markets, rows))
    return {"signals": signals, "filled": len(filled), "missed_entries": missed,
            "unverified_entries": signals - len(filled) - missed,
            "unverified_exits": sum(r.get("exit") == "UNVERIFIED" for r in filled),
            "missed_exits": sum(r.get("exit") == "MISSED" for r in filled),
            "resolved_exits": len(exits), "fill_rate": fraction(len(filled), signals),
            "target_hits": sum(r.get("target", False) for r in filled),
            "observed_resolved_net": sum(exits),
            "net_per_signal": fraction(sum(exits), signals) if complete else None,
            "net_per_signal_market_clustered_95": interval,
            "net_per_filled_trade": fraction(sum(exits), len(filled)) if len(exits) == len(filled) else None,
            "win_rate": fraction(sum(x > 0 for x in exits), len(exits)),
            "max_drawdown_resolved_only": drawdown if exits else None}


def directional_metrics(pairs, total):
    valid = [(p, actual) for p, actual in pairs if actual in CLASSES]
    calls = [(p, actual) for p, actual in valid if p in ("UP", "DOWN")]
    correct = sum(p == actual for p, actual in calls)
    return {"opportunities": total, "correct": correct, "wrong": len(calls) - correct,
            "wait": sum(p == "WAIT" for p, _ in valid), "flat_prediction": sum(p == "FLAT" for p, _ in valid),
            "flat_correct": sum(p == actual == "FLAT" for p, actual in valid),
            "invalid": total - len(valid), "accuracy": fraction(correct, len(calls)),
            "coverage": fraction(len(calls), len(valid)), "wilson_95_unclustered": wilson(correct, len(calls))}


def comparison(test, buckets):
    reports = {}
    for horizon in HORIZONS:
        items = [r for r in test if r[2] == horizon]
        valid = [r for r in items if r[-1] and r[-1]["actual"] in CLASSES]
        reports[horizon] = report = {
            "markets": len({r[0] for r in items}),
            "momentum": directional_metrics([(r[3], r[-1]["actual"]) for r in valid], len(items)),
            "no_change": directional_metrics([("FLAT", r[-1]["actual"]) for r in valid], len(items)),
            "no_change_bid_mae": fraction(sum(abs(r[4][0] - r[-1]["bid"]) for r in valid), len(valid)),
            "non_ai_paper_control": {d: execution_metrics([r[-1]["paths"][d] if r[-1] else {} for r in items[::2]])
                                     for d in DELAYS},
        }
        matched = []
        for row in items:
            estimates = {name: group.get(context(name, row)) for name, group in buckets.items()}
            if estimates.get("Book") is not None:
                matched.append((row, estimates))
        for name in buckets:
            paired = [(r, e) for r, e in matched if e[name] is not None]
            directional = [(r, e) for r, e in paired if r[-1] and r[-1]["actual"] in CLASSES]
            scored = [(r, e[name][0], e[name][1]) for r, e in directional]
            calibration = defaultdict(list)
            for row, p, _ in scored:
                best = max(CLASSES, key=p.get)
                calibration[min(9, int(p[best] * 10))].append((p[best], best == row[-1]["actual"]))
            thresholds = {}
            for threshold in THRESHOLDS:
                pairs = []
                for row, p, _ in scored:
                    best = max(CLASSES, key=p.get)
                    pairs.append((best if p[best] >= threshold else "WAIT", row[-1]["actual"]))
                thresholds[threshold] = directional_metrics(pairs, len(scored))
                calls = thresholds[threshold]["correct"] + thresholds[threshold]["wrong"]
                thresholds[threshold]["coverage_of_all_verifiable"] = fraction(calls, len(valid))
                thresholds[threshold]["market_clustered_95"] = clustered_interval(
                    (r[0], pred == actual, 1)
                    for ((r, _, _), (pred, actual)) in zip(scored, pairs) if pred in ("UP", "DOWN")
                )
            opportunities = [r for r, e in paired if (e[name][0]["UP"] >= .55
                             and e[name][2]["mean_net_per_signal"] is not None
                             and e[name][2]["mean_net_per_signal"] > 0)]
            targets = [(e[name][2]["p_target_before_stop_per_signal"], r[-1]["paths"][5])
                       for r, e in paired if r[-1]]
            targets = [(p, out) for p, out in targets if p is not None and
                       (out.get("filled") is False or out.get("net") is not None)]
            report[name] = {
                "positive_net_research_signals": len(opportunities),
                "execution": {d: execution_metrics([r[-1]["paths"][d] if r[-1] else {} for r in opportunities],
                                                   markets=[r[0] for r in opportunities]) for d in DELAYS},
                "target_brier_at_5s": fraction(sum((p-out.get("target", False))**2 for p, out in targets), len(targets)),
                "target_brier_n": len(targets),
                "regimes_at_055": {
                    label: directional_metrics(
                        [(max(CLASSES, key=p.get) if max(p.values()) >= .55 else "WAIT", r[-1]["actual"])
                         for r, p, _ in group], len(group))
                    for label, group in (
                        ("tight_spread", [x for x in scored if round(x[0][4][1] - x[0][4][0], 4) <= .03]),
                        ("wide_spread", [x for x in scored if round(x[0][4][1] - x[0][4][0], 4) > .03]),
                        ("deep_top_bid", [x for x in scored if x[0][4][2] >= 5]),
                        ("thin_top_bid", [x for x in scored if x[0][4][2] < 5]),
                    )
                },
                "matched": len(scored), "without_matched_estimate": len(valid) - len(scored),
                "matched_unverifiable_direction": len(paired) - len(scored),
                "brier_multiclass": fraction(sum(brier(p, r[-1]["actual"]) for r, p, _ in scored), len(scored)),
                "brier_difference_to_book_clustered_95": clustered_interval(
                    (r[0], brier(e[name][0], r[-1]["actual"]) - brier(e["Book"][0], r[-1]["actual"]), 1)
                    for r, e in directional
                ),
                "matched_book_brier": fraction(sum(brier(e["Book"][0], r[-1]["actual"]) for r, e in directional),
                                               len(directional)),
                "future_bid_mae": fraction(sum(abs(bid - r[-1]["bid"]) for r, _, bid in scored), len(scored)),
                "calibration": {key: {"n": len(a), "confidence": mean(x for x, _ in a),
                                      "observed": mean(y for _, y in a)} for key, a in sorted(calibration.items())},
                "thresholds": thresholds,
            }
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", required=True)
    for flag in ("development-start", "validation-start", "prospective-start", "end"):
        parser.add_argument("--" + flag, required=True, type=float, help="UTC Unix seconds")
    parser.add_argument("--delivery-seconds", required=True, type=float, help="Assumed alert delivery delay")
    args = parser.parse_args()
    cuts = (args.development_start, args.validation_start, args.prospective_start, args.end)
    if (not all(map(math.isfinite, (*cuts, args.delivery_seconds)))
            or not cuts[0] < cuts[1] < cuts[2] < cuts[3] or args.delivery_seconds < 0):
        parser.error("Require finite ordered non-overlapping cutoffs and a nonnegative delivery delay")
    with open_readonly(args.ledger) as db:
        db.execute("BEGIN")
        train, validate, prospective = (list(samples(db, a, b, args.delivery_seconds))
                                         for a, b in zip(cuts, cuts[1:]))
    models = {name: fit(name, train) for name in ("Market base rate", "Book", "Book plus momentum", "Book momentum and BTC")}
    print(json.dumps({"cutoffs_utc": cuts, "assumed_delivery_seconds": args.delivery_seconds,
                      "training_markets": len({r[0] for r in train}),
                      "validation": comparison(validate, models), "prospective": comparison(prospective, models)},
                     indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
