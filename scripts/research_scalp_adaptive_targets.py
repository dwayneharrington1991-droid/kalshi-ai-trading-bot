"""Offline target choice using decision-time asks and delay-adjusted hazard probabilities."""
import argparse
from collections import defaultdict
import json
from pathlib import Path

import research_scalp as sc
import research_scalp_hazard as hz
from research_scalp3_tpx import markets
from research_scalp_execution_audit import execute_exit, opening_time
from research_xex import cluster_ci
from scalp_targets import load_table, target_for

FIXED_CONTROLS = (1, 3, 5)
OBJECTIVES = (*FIXED_CONTROLS, 8, 12)
HIT_FLOOR = .65
MAX_REVERSAL = .05  # Large probability inversions across price thresholds invalidate a choice.


def fixed_bid(ask, multiplier, objective_cents):
    """Smallest supported cent bid meeting the objective at the decision ask."""
    return next((c / 100 for c in range(1, 100)
                 if sc.exit_net(c / 100, ask, multiplier) >= objective_cents / 100 - 1e-9), None)


def policy_result(rows, times, context, side, ask, fill, fm, delay, bid, *, use_stop=True):
    d = context["decision"]
    floor = -ask - sc.fee(ask, 1, fm)
    if fill is None:
        return {"seconds": 0, "event": hz.NO_EVENT, "net": None, "net_floor": floor}
    if fill[1] > ask + 1e-9:
        return {"seconds": hz.DEADLINE, "event": hz.NO_EVENT, "net": 0., "net_floor": 0.}
    at, paid = fill
    seconds, event = hz.outcome(rows, times, side, d, at, paid, fm, delay, target_bid=bid,
                                stop=hz.STOP if use_stop else None)
    trade = execute_exit(rows, times, side, at, paid, bid, d + hz.DEADLINE, fm, delay,
                         "target_with_stop" if use_stop else "target_table")
    return {"seconds": seconds, "event": event, "net": trade["net"], "net_floor": -trade["entry_cost"]}


def sample_market(market, delay, books, cross, table):
    observations = []
    rows = market["rows"]
    for context, side, ask, fill, fm, times in hz.opportunities(market, delay, books, cross):
        objectives = {}
        for cost in OBJECTIVES:
            bid = fixed_bid(ask, fm, cost)
            if bid is not None:
                objectives[cost] = dict(context, bid=bid, **policy_result(
                    rows, times, context, side, ask, fill, fm, delay, bid))
        base_bid = target_for(table, ask, 900 - context["decision"])
        baseline = (policy_result(rows, times, context, side, ask, fill, fm, delay, base_bid, use_stop=False)
                    if base_bid is not None else None)
        observations.append((context, objectives, baseline))
    return observations


def pick(probabilities):
    """Choose a feasible objective using only the frozen probabilities and fixed gates."""
    ordered = sorted(probabilities.items())
    if any(b > a + MAX_REVERSAL for (_, a), (_, b) in zip(ordered, ordered[1:])):
        return None
    return max((cost for cost, chance in ordered if chance >= HIT_FLOOR), default=None)


def row_key(context):
    return context["ticker"], context["decision"]


def summarize(selections, denominator):
    sums = defaultdict(lambda: [0., 0])
    wins = defaultdict(lambda: [0, 0])
    resolved, positives, hits, verified = [], 0, 0, 0
    equity = high_water = drawdown = 0.0
    target_bids = []
    for ticker, sample in selections:
        net = sample["net_floor"] if sample["net"] is None else sample["net"]
        sums[ticker][0] += net
        equity += net
        high_water = max(high_water, equity)
        drawdown = max(drawdown, high_water - equity)
        sums[ticker][1] += 1
        wins[ticker][0] += sample["net"] is not None and sample["net"] > 0
        wins[ticker][1] += 1
        if (bid := sample.get("bid")) is not None:
            target_bids.append(bid)
        if sample["net"] is not None:
            resolved.append(sample["net"])
            positives += sample["net"] > 0
        actual = hz.target_outcome(sample, hz.DEADLINE)
        if actual is not None:
            hits += actual
            verified += 1
    n = len(selections)
    return {"eligible_opportunities": denominator, "calls": n, "market_count": len(sums),
            "coverage": n / denominator if denominator else None, "verified_target_outcomes": verified,
            "target_hits": hits, "target_misses": verified - hits,
            "target_hit_rate_verified": hits / verified if verified else None,
            "unresolved_pnl": n - len(resolved),
            "win_rate_resolved": positives / len(resolved) if resolved else None,
            "profitable_fraction_all_calls_bounds": ([positives / n, (positives + n - len(resolved)) / n]
                                                      if n else None),
            "profitable_fraction_lower_bound_ci95_markets": cluster_ci(wins),
            "net_per_call": sum(resolved) / n if n and len(resolved) == n else None,
            "net_per_eligible_opportunity_lower_bound": (sum(x[0] for x in sums.values()) / denominator
                                                         if denominator else None),
            "net_per_call_lower_bound": sum(x[0] for x in sums.values()) / n if n else None,
            "net_lower_bound_ci95_markets": cluster_ci(sums), "full_loss_imputed_max_drawdown": drawdown,
            "mean_selected_target_bid": sum(target_bids) / len(target_bids) if target_bids else None}


def evaluate(splits, feature):
    _, calibration, test = splits
    controls = {str(cost): summarize([(ctx["ticker"], choices[cost]) for ctx, choices, _ in test if cost in choices], len(test))
                for cost in FIXED_CONTROLS}
    fixed = summarize([(ctx["ticker"], b) for ctx, _, b in test if b is not None], len(test))
    predictions = defaultdict(dict)
    comparison = {}
    for objective in OBJECTIVES:
        pre, cal, later = ([rows[objective] for _, rows, _ in cohort if objective in rows] for cohort in splits)
        if len({row["ticker"] for row in later}) < hz.MIN_MARKETS:
            continue
        if (result := hz.benchmark(pre, cal, [*cal, *later], feature, "logistic")) is None:
            continue
        probs, model = result
        for rec, p in zip([*cal, *later], probs[:, -1]):
            predictions[row_key(rec)][objective] = float(p)
        horizon_reports = {}
        for horizon in hz.HORIZONS:
            comparable = [(float(p), y) for rec, p in zip(later, probs[len(cal):, horizon // hz.STEP - 1])
                          if (y := hz.target_outcome(rec, horizon)) is not None]
            horizon_reports[horizon] = {"verified": len(comparable),
                                        "censored": len(later) - len(comparable),
                                        "brier": sum((p-y)**2 for p, y in comparable) / len(comparable) if comparable else None}
        elapsed = [hz.target_curve(cdf, (hz.DEADLINE,))[hz.DEADLINE]["seconds_given_target_hit"]
                   for cdf in probs[len(cal):] if cdf[-1] > 0]
        model.update({"test_n": len(later), "test_horizons": horizon_reports,
                      "mean_estimated_time_seconds_given_hit": float(sum(elapsed)/len(elapsed)) if elapsed else None})
        comparison[objective] = model
    if len(comparison) < 2:
        return {"status": "INSUFFICIENT_TRAINING_OR_CALIBRATION", "fixed_targets": comparison,
                "fixed_objective_later": controls, "fixed_table_later": fixed}

    def selected(cohort):
        for context, choices, baseline in cohort:
            level = pick(predictions.get(row_key(context), {}))
            if level is not None and level in choices:
                yield context["ticker"], choices[level], baseline

    cal_summary = summarize([(t, model) for t, model, _ in selected(calibration)], len(calibration))
    ci = cal_summary["net_lower_bound_ci95_markets"]
    permitted = cal_summary["market_count"] >= hz.MIN_MARKETS and ci is not None and ci[0] > 0
    later_calls = list(selected(test)) if permitted else []
    test_summary = summarize([(t, model) for t, model, _ in later_calls], len(test))
    paired = [(t, model, base) for t, model, base in later_calls if base is not None]
    matched_count = len(paired)
    return {"status": "DEVELOPMENT_COMPARISON" if permitted else "NO_POSITIVE_CALIBRATION_EDGE",
            "fixed_targets": comparison, "adaptive_calibration": cal_summary, "adaptive_later": test_summary,
            "fixed_objective_later": controls, "fixed_table_later": fixed,
            "matched_adaptive_later": summarize([(t, model) for t, model, _ in paired], matched_count),
            "matched_fixed_table_later": summarize([(t, base) for t, _, base in paired], matched_count)}


def load_groups(paths, delay, books, cross, table):
    c = hz.contract
    cut = [c.epoch(v) for v in (c.TRAIN_START, c.CALIBRATION_START, c.TEST_START, c.TEST_END)]
    groups, seen = [[], [], []], set()
    for m in markets(paths, c.TRAIN_START, c.TEST_END):
        start = opening_time(m)
        split = next((i for i, (lo, hi) in enumerate(zip(cut, cut[1:])) if lo <= start and start + 900 < hi), None)
        if split is None:
            continue
        if start in seen or m["ticker"] in seen:
            raise ValueError("duplicate or overlapping market export")
        seen.update((start, m["ticker"]))
        groups[split].extend(sample_market(m, delay, books, cross, table))
    for group in groups:
        group.sort(key=lambda item: (item[0]["opened"], item[0]["decision"]))
    return groups


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--kalshi", nargs="+", required=True)
    ap.add_argument("--books", nargs="*", default=[])
    ap.add_argument("--cross", nargs="*", default=[])
    ap.add_argument("--delay", type=int, choices=hz.DELAYS, required=True)
    ap.add_argument("--table", type=Path, default=Path(__file__).resolve().parents[1] /
                    "research_artifacts/hznp/target_table_v1.json")
    args = ap.parse_args()
    table = load_table(args.table)
    if table is None:
        ap.error("frozen target-table digest is unavailable or mismatched")
    c = hz.contract
    cutoff = c.epoch(c.TEST_END)
    books = c.load_pre_cutoff(args.books, "books", cutoff)
    cross = c.load_pre_cutoff(args.cross, "cross", cutoff)
    try:
        groups = load_groups(args.kalshi, args.delay, books, cross, table)
    except ValueError as exc:
        ap.error(str(exc))
    print(json.dumps({"delay": args.delay, "scopes": [len(g) for g in groups],
                      "kalshi": evaluate(groups, "base"),
                      "multi_engine": evaluate(groups, "full") if books or cross else {"status": "FEATURES_UNAVAILABLE"}},
                     indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
