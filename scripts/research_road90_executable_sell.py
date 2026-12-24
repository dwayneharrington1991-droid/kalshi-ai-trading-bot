"""Develop causal sell timing and audit 30-second quote coverage on independent turns."""
import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

import numpy as np

from registry_fingerprints import closure
from research_engine_c_streamed import preflight
from research_lower_price_scalps import DELAYS, asof_quote, economics, opportunities
from research_master_coordination import guard_cohort
from research_road90 import HORIZONS, fit_predict, phase_quotes
from research_scalp import SIDES, exit_net, fee
from research_scalp_execution_audit import ARRIVAL_WINDOW, MAX_AGE, execute_exit, first_order_quote, price
from research_sledgehammer_cohort import pinned_json, registry, utc_now
from research_xex import cluster_ci

ABSOLUTE_TARGETS = (.65, .70, .75)
EXIT_ADVANTAGES = (0., .02, .05)
SHADOW_OFFSETS = (0, 5, 10, 15, 20, 25)
BASELINES = {"fixed_time": "fixed_time", "target_stop": "target_with_stop",
             "deterioration": "target_with_deterioration"}
MIN_FIT_MARKETS = 30


@dataclass
class Checkpoint:
    features: tuple
    sell_net: float | None
    edge: float | None


@dataclass
class Opportunity:
    ticker: str
    opened: float
    status: str
    risk: float
    cap: float
    baseline: dict
    checks: list


def protocol_sha256():
    files = closure((Path(__file__).stem,))
    return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode("ascii")).hexdigest()


def continuous_bid_path(rows, times, side, start, end):
    """Keep only the prefix for which a target or stop can be identified."""
    bid_times, bids = [], []
    previous = start
    for i in range(bisect_right(times, start), bisect_right(times, end)):
        t = times[i]
        bid = price(rows[i], side, t)
        if bid is None:
            continue
        received = t - rows[i]["quote_age"]
        if received <= previous:
            continue
        if received - previous > MAX_AGE:
            break
        bid_times.append(t)
        bids.append(bid)
        previous = received
    return bid_times, bids, min(end, previous + MAX_AGE)


def sell_features(rows, times, side, cut, decision, deadline, paid, target, peak):
    current = asof_quote(rows, times, side, cut)
    if current is None:
        return None
    bid, ask, imbalance, row = current
    lag = asof_quote(rows, times, side, cut - 30)
    _, _, _, size = SIDES[side]
    return (bid, ask - bid, imbalance, np.log1p(row[size]), bid - paid, peak - bid,
            bid - lag[0] if lag else 0., lag is None, target - bid, (cut - decision) / 300,
            (deadline - cut) / 300, cut - (row["t"] - row["quote_age"]))


def opportunity(sample, rows, times, multiplier, entry, horizon, delay, target):
    ticker, opened, decision, side, ask = (sample[k] for k in ("ticker", "opened", "decision", "side", "ask"))
    risk = ask + fee(ask, 1, multiplier) + .01
    deadline = decision + horizon
    if deadline + delay + ARRIVAL_WINDOW >= 900 or target <= ask:
        raise ValueError("invalid target or horizon for executable exit")
    if entry is None:
        return Opportunity(ticker, opened, "entry_unobserved", risk, 1., dict.fromkeys(BASELINES), [])
    filled, paid = entry
    if paid > ask + 1e-9:
        return Opportunity(ticker, opened, "verified_miss", 0., 0., dict.fromkeys(BASELINES, 0.), [])

    path_t, path_bid, path_through = continuous_bid_path(rows, times, side, filled, deadline)
    controls = {key: execute_exit(rows, times, side, filled, paid, target, deadline, multiplier, delay, rule)
                for key, rule in BASELINES.items()}
    baseline = {key: result["net"] if key == "fixed_time" or result["trigger_at"] <= path_through else None
                for key, result in controls.items()}
    stop = controls["target_stop"]
    cutoffs = range(decision + 60, deadline, 30)
    records, peak, observed = [], paid, 0
    for cut in cutoffs:
        if cut >= stop["trigger_at"] or cut > path_through:
            break
        while observed < len(path_t) and path_t[observed] <= cut:
            peak = max(peak, path_bid[observed])
            observed += 1
        features = sell_features(rows, times, side, cut, decision, deadline, paid, target, peak)
        if features is None:
            continue
        arrival = cut + delay
        sale = first_order_quote(rows, times, side, arrival, arrival + ARRIVAL_WINDOW)
        net = round(exit_net(sale[1], paid, multiplier), 10) if sale is not None else None
        edge = baseline["target_stop"] - net if net is not None and baseline["target_stop"] is not None else None
        records.append(Checkpoint(features, net, edge))
    entry_cost = paid + fee(paid, 1, multiplier)
    return Opportunity(ticker, opened, "filled", entry_cost + .01, 1 - entry_cost, baseline, records)


def sparse_snapshots(rows, offset, cadence=30):
    """Keep actual receipts on this sampling grid, without changing their timestamps."""
    retained = []
    previous = None
    for row in rows:
        bucket = int((row["t"] - offset) // cadence)
        if previous is None or bucket > previous:
            retained.append(row)
            previous = bucket
    return retained


def receipt_coverage(report, sample, rows, times, sparse, sparse_times, horizon, delay):
    decision, side, ask = (sample[k] for k in ("decision", "side", "ask"))
    report["eligible_decisions"] += 1
    for name, start, entry in (("entry", decision + delay, True), ("horizon_bid", decision + horizon + delay, False)):
        full = first_order_quote(rows, times, side, start, start + ARRIVAL_WINDOW, entry=entry)
        thin = first_order_quote(sparse, sparse_times, side, start, start + ARRIVAL_WINDOW, entry=entry)
        report[f"full_{name}_observed"] += full is not None
        report[f"30s_{name}_observed"] += thin is not None
        report[f"lost_{name}_after_sampling"] += full is not None and thin is None
        if entry:
            report["full_entry_limit_met"] += full is not None and full[1] <= ask + 1e-9
            report["30s_entry_limit_met"] += thin is not None and thin[1] <= ask + 1e-9


def collect(tape, delay):
    result = defaultdict(list)
    coverage = {h: {offset: Counter() for offset in SHADOW_OFFSETS} for h in HORIZONS}
    for market in tape:
        sparse = {offset: sparse_snapshots(market["rows"], offset) for offset in SHADOW_OFFSETS}
        sparse_times = {offset: [r["t"] for r in sampled] for offset, sampled in sparse.items()}
        for sample, rows, times, multiplier, entry in opportunities(market, delay):
            if not .35 <= sample["ask"] <= .45:
                continue
            for horizon in HORIZONS:
                for offset in SHADOW_OFFSETS:
                    receipt_coverage(coverage[horizon][offset], sample, rows, times, sparse[offset],
                                     sparse_times[offset], horizon, delay)
                for target in ABSOLUTE_TARGETS:
                    result[horizon, target].append(opportunity(sample, rows, times, multiplier, entry, horizon,
                                                               delay, target))
    return result, coverage


def fit_columns(train):
    rows = [c for item in train for c in item.checks if c.edge is not None]
    return [c.features for c in rows], [c.edge for c in rows]


def forecast(algorithm, train, assessment):
    x, y = fit_columns(train)
    matrix = [c.features for item in assessment for c in item.checks]
    if not matrix:
        return {i: [] for i in range(len(assessment))}
    if algorithm == "ridge":
        output = fit_predict(x, y, matrix, False, 10.)
    else:
        from sklearn.ensemble import HistGradientBoostingRegressor

        model = HistGradientBoostingRegressor(max_iter=80, learning_rate=.05, max_leaf_nodes=15,
                                              min_samples_leaf=30, early_stopping=False, random_state=0)
        output = model.fit(x, y).predict(matrix)
    cuts = np.cumsum([len(item.checks) for item in assessment])
    return dict(enumerate(np.split(output, cuts[:-1])))


def dynamic_exit(item, predicted, advantage):
    for checkpoint, edge in zip(item.checks, predicted):
        if edge < -advantage:
            return checkpoint.sell_net, True
    return item.baseline["target_stop"], False


def measure(items, policy, forecasts=None, advantage=0.):
    ledger, conservative, paired = [], defaultdict(lambda: [0., 0]), defaultdict(lambda: [0., 0])
    triggers = observed_pairs = lost_winners = avoided_large_losses = 0
    for ix, item in enumerate(items):
        if forecasts is None:
            net = item.baseline[policy]
            reused_reference = policy == "target_stop"
        else:
            net, fired = dynamic_exit(item, forecasts[ix], advantage)
            triggers += fired
            reused_reference = not fired
        reference = item.baseline["target_stop"]
        lower = net if net is not None else -item.risk
        ledger.append({"ticker": item.ticker, "entry": item.status, "net": net, "lower": lower,
                       "hit": None, "time_hit": None})
        total = conservative[item.ticker]
        # When even the reference is unknown, use its best possible payout.
        if reused_reference:
            total[0] += 0.
        else:
            total[0] += lower - (reference if reference is not None else item.cap)
        total[1] += 1
        if net is not None and reference is not None:
            pair = paired[item.ticker]
            pair[0] += net - reference
            pair[1] += 1
            observed_pairs += 1
            lost_winners += net <= 0 < reference
            avoided_large_losses += reference <= -.10 < net
    results = economics(ledger, len(items))
    if items:
        results["conservative_delta_per_opportunity"] = sum(score[0] for score in conservative.values()) / len(items)
    results.update(early_exit_triggers=triggers, observed_pairs=observed_pairs,
                   lost_winners=lost_winners, avoided_large_losses=avoided_large_losses,
                   observed_paired_delta_ci95=cluster_ci(paired), conservative_delta_ci95=cluster_ci(conservative))
    return results


def evaluate(fit, assess):
    if not assess:
        return {"status": "NO_ELIGIBLE_ROWS"}
    if {x.ticker for x in fit} & {x.ticker for x in assess}:
        raise ValueError("fit and assessment market overlap")
    boundary = min(x.opened for x in assess)
    if any(x.opened >= boundary for x in fit):
        raise ValueError("fit is not chronological")
    past = [item for item in fit if item.opened + 900 < boundary]
    supported = {item.ticker for item in past if any(check.edge is not None for check in item.checks)}
    result = {"fit_markets_with_observed_edges": len(supported), "assessment_opportunities": len(assess),
              "matched_baselines": {key: measure(assess, key) for key in BASELINES}}
    if len(supported) < MIN_FIT_MARKETS:
        return {**result, "status": "INSUFFICIENT_TRAINING_COVERAGE"}
    result["status"] = "DEVELOPMENT_ONLY"
    result["early_exit_policies"] = {}
    for model in ("ridge", "hist_gradient_boosting"):
        predictions = forecast(model, past, assess)
        result["early_exit_policies"][model] = {cut: measure(assess, None, predictions, cut) for cut in EXIT_ADVANTAGES}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path, required=True)
    parser.add_argument("--registry-sha256", required=True)
    parser.add_argument("--delay", type=int, choices=DELAYS, action="append")
    for phase in ("fit", "calibration"):
        parser.add_argument(f"--{phase}", type=Path, required=True)
        parser.add_argument(f"--{phase}-sha256", required=True)
    a = parser.parse_args()
    try:
        plan = registry(a.registry, a.registry_sha256)
        guard_cohort(plan)
        if pinned_json(a.registry, plan.digest)["road90_sell_timing_sha256"] != protocol_sha256():
            raise ValueError("the exact sell experiment must be registered")
        if not max(plan.frozen, plan.spans["calibration"][1]) <= utc_now() < plan.spans["prospective"][0]:
            raise ValueError("only released development data in the registered gap are allowed")
        preflight()
        output = {}
        for delay in sorted(set(a.delay or DELAYS)):
            (fit, _), (assess, resolution) = [
                collect(phase_quotes(getattr(a, phase), getattr(a, f"{phase}_sha256"), plan, phase), delay)
                for phase in ("fit", "calibration")
            ]
            output[delay] = {"resolution_audit": resolution, "comparisons": {
                f"{horizon}s_{int(target * 100)}c": evaluate(fit[horizon, target], assess[horizon, target])
                for horizon in HORIZONS for target in ABSOLUTE_TARGETS}}
        print(json.dumps({"registry_sha256": plan.digest, "mode": "development_only", "by_delay": output},
                         allow_nan=False))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
