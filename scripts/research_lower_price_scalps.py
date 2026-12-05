"""Pre-protection study of low-price entries, executable exits and net profit."""
import argparse
from bisect import bisect_right
from collections import defaultdict
import csv
import gzip
import hashlib
from itertools import product
import json
import math
from pathlib import Path

import numpy as np

import research_contract_price as contract
import research_scalp as sc
import research_scalp_hazard as hazard
from research_scalp3_tpx import markets
from research_scalp_adaptive_targets import OBJECTIVES, fixed_bid
from research_scalp_execution_audit import ARRIVAL_WINDOW, execute_exit, first_order_quote, price
from research_xex import cluster_ci
from scalp_targets import MAX_ENTRY_ASK, MIN_ENTRY_ASK, PREFERRED_MAX_ASK
from verify_sledgehammer_development import audit

HORIZONS = (30, 60, 120, 180, 300)
DELAYS = hazard.DELAYS
DECISION_SLOTS = (90, 450)
THRESHOLDS = (.70, .85, .97)
EXIT_POLICIES = ("target_table", "target_with_deterioration")
BANDS = ("20-40", "41-50", "51-65", "66-70")
FEATURES = {
    "price": ("ask", "spread", "fraction_left", "is_up"),
    "transitions": ("ask", "spread", "fraction_left", "is_up", "strike_distance_bps", "book_imbalance",
                    "bid_acceleration", "spread_change", "imbalance_change", "failed_breakout", "volatility_ratio"),
}
FLOW_FEATURES = ("coinbase_pressure_acceleration", "kraken_pressure_acceleration", "pressure_disagreement",
                 "price_move_disagreement", "flow_bid_divergence")


class FlowHistory:
    """Public one-second flow observations indexed by receipt time."""

    def __init__(self, records):
        self.rows = sorted(records)
        self.times = [r[0] for r in self.rows]
        if any(a == b for a, b in zip(self.times, self.times[1:])):
            raise ValueError("duplicate public flow receipt timestamp")

    def pressure(self, start, end):
        return self.inspect_pressure(start, end)[0]

    def inspect_pressure(self, start, end):
        first, last = bisect_right(self.times, start), bisect_right(self.times, end)
        section = self.rows[first:last]
        if not section:
            return None, "no_covered_receipts"
        if section[0][0] - start > 1.5 or end - section[-1][0] > 1.5:
            return None, "boundary_gap"
        if any(b[0] - a[0] > 1.5 for a, b in zip(section, section[1:])):
            return None, "internal_gap"
        buy, sell = (sum(r[i] for r in section) for i in (2, 3))
        if buy + sell <= 0:
            return None, "zero_executed_volume"
        return ((buy - sell) / (buy + sell), section[-1][1]), "observed"


def load_verified_flow(path):
    venues = {"coinbase": [], "kraken": []}
    with gzip.open(path, "rt", newline="") as stream:
        for row in csv.DictReader(stream):
            spot = row.get("venue")
            if spot not in venues or row.get("status") != "LIVE":
                continue
            try:
                t, mid, buy, sell, coverage = (float(row[k]) for k in ("ts", "mid", "buy_1s", "sell_1s", "trade_cov_s"))
            except (KeyError, TypeError, ValueError):
                continue
            if all(math.isfinite(x) for x in (t, mid, buy, sell, coverage)) and min(buy, sell) >= 0 and mid > 0 and coverage == 1:
                venues[spot].append((t, mid, buy, sell))
    return {k: FlowHistory(rows) for k, rows in venues.items()}


def flow_features(flow, at, side, bid_change):
    if not flow or bid_change is None:
        return {}
    windows = []
    for name in ("coinbase", "kraken"):
        series = flow[name]
        earlier, recent = series.pressure(at - 30, at - 10), series.pressure(at - 10, at)
        if earlier is None or recent is None:
            return {}
        windows.append((earlier, recent))
    (cb_old, cb_now), (kr_old, kr_now) = windows
    sign = 1 if side == "UP" else -1
    average_pressure = (cb_now[0] + kr_now[0]) / 2 * sign
    return dict(zip(FLOW_FEATURES, (sign * (cb_now[0] - cb_old[0]), sign * (kr_now[0] - kr_old[0]),
                sign * (cb_now[0] - kr_now[0]), sign * 10_000 * (cb_now[1] / cb_old[1] - kr_now[1] / kr_old[1]),
                average_pressure * max(-1., min(1., -20 * bid_change)))))


def entry_band(ask):
    if not MIN_ENTRY_ASK <= ask <= MAX_ENTRY_ASK:
        return None
    if ask <= .40:
        return "20-40"
    if ask <= .50:
        return "41-50"
    return "51-65" if ask <= PREFERRED_MAX_ASK else "66-70"


def asof_quote(rows, times, side, t):
    index = bisect_right(times, t) - 1
    if index < 0:
        return None
    row = rows[index]
    bid, ask = price(row, side, t), price(row, side, t, entry=True)
    if bid is None or ask is None:
        return None
    _, ask_size, _, bid_size = sc.SIDES[side]
    depth = (row[bid_size] - row[ask_size]) / (row[bid_size] + row[ask_size])
    return bid, ask, depth, row


def decision_features(rows, times, side, decision, current, *, flow=None, opened=0.):
    bid, ask, depth, row = current
    ref_age = sc.num(row.get("ref_age"), 0, 5)
    ref, strike = (sc.num(row.get(k), 1) for k in ("ref", "strike"))
    strike_distance = None
    if (ref_age is not None and 0 <= row["t"] - ref_age
            and decision - (row["t"] - ref_age) <= 5 and ref is not None and strike is not None):
        strike_distance = (ref / strike - 1) * (10_000 if side == "UP" else -10_000)
    result = {"ask": ask, "spread": ask - bid, "fraction_left": (900 - decision) / 900,
              "is_up": float(side == "UP"), "strike_distance_bps": strike_distance, "book_imbalance": depth}
    history = [asof_quote(rows, times, side, decision - shift) for shift in (10, 20, 30, 40, 50, 60)]
    if history[0] is not None:
        last_bid, last_ask, last_depth, _ = history[0]
        result.update(spread_change=(ask - bid) - (last_ask - last_bid), imbalance_change=depth - last_depth)
        result.update(flow_features(flow, opened + decision, side, bid - last_bid))
        if history[1] is not None:
            result["bid_acceleration"] = (bid - last_bid) - (last_bid - history[1][0])
    if all(quote is not None for quote in history):
        path = np.asarray([bid, *(quote[0] for quote in history)])
        moves = np.abs(np.diff(path))
        result["failed_breakout"] = float(path[1:4].max() - max(bid, path[4]))
        result["volatility_ratio"] = float((moves[:3].sum() + .01) / (moves[3:].sum() + .01))
    return result


def opportunities(market, delay, flow=None, *, only_band=None):
    rows = market["rows"]
    times = [sc.num(row.get("t"), 0, 900) for row in rows]
    if None in times or any(a >= b for a, b in zip(times, times[1:])):
        raise ValueError("invalid or duplicate quote timestamps")
    multiplier = sc.num(market.get("fee_multiplier"), 0, 10)
    if multiplier is None:
        raise ValueError("unverified fee multiplier")
    opened = contract.epoch(market["opens_at"])
    # Reserve the complete longest horizon and exit reaction across both sides.
    # No future fill, winner or price change can pick the contract at a decision.
    for decision in DECISION_SLOTS:
        quotes = [(side, q) for side in sc.SIDES if (q := asof_quote(rows, times, side, decision)) is not None
                  and (band := entry_band(q[1])) is not None and only_band in (None, band)]
        if not quotes:
            continue
        side, quote = min(quotes, key=lambda pair: (pair[1][1] > PREFERRED_MAX_ASK,
                                                   pair[1][1] - pair[1][0], pair[1][1], pair[0]))
        ask = quote[1]
        features = decision_features(rows, times, side, decision, quote, flow=flow, opened=opened)
        earliest = decision + delay
        entry = first_order_quote(rows, times, side, earliest, earliest + ARRIVAL_WINDOW, entry=True)
        yield dict(ticker=market["ticker"], opened=opened,
                   decision=decision, side=side, ask=ask,
                   band=entry_band(ask), features=features), rows, times, multiplier, entry


def replay(sample, rows, times, multiplier, entry, horizon, objective, delay, policy, *, confirm_deterioration=None):
    ask = sample["ask"]
    target = fixed_bid(ask, multiplier, objective)
    if target is None or (sample["band"] == "66-70" and objective < 3):
        return None
    lower = -ask - sc.fee(ask, 1, multiplier)
    if entry is None:
        return dict(sample, net=None, lower=lower, entry="UNVERIFIABLE", hit=None, time_hit=None)
    if entry[1] > ask + 1e-9:
        return dict(sample, net=0., lower=0., entry="MISSED", hit=False, time_hit=None)
    outcome = execute_exit(rows, times, sample["side"], *entry, target, sample["decision"] + horizon,
                           multiplier, delay, policy, confirm_deterioration=confirm_deterioration)
    net = outcome["net"]
    hit = None if net is None else outcome["reason"] == "TARGET" and outcome["target_executed"]
    return dict(sample, net=net, lower=-outcome["entry_cost"] if net is None else net, entry="FILLED",
                hit=hit, time_hit=outcome["exit_at"] - sample["decision"] if hit else None)


def vector(record, fields):
    values = [record["features"].get(k) for k in fields]
    return [0. if v is None else v for v in values] + [float(v is None) for v in values]


def train_predict(train, calibration, test, fields):
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    known = [[r for r in group if r["net"] is not None] for group in (train, calibration)]
    if any(len({r["ticker"] for r in group}) < hazard.MIN_MARKETS or len({r["net"] > 0 for r in group}) < 2
           for group in known):
        return None
    x = lambda group: np.asarray([vector(r, fields) for r in group])
    estimator = make_pipeline(StandardScaler(), LogisticRegression(C=.1, max_iter=500))
    estimator.fit(x(known[0]), [r["net"] > 0 for r in known[0]])
    calibrator = LogisticRegression(C=1., max_iter=500)
    calibrator.fit(estimator.decision_function(x(known[1])).reshape(-1, 1), [r["net"] > 0 for r in known[1]])
    return [calibrator.predict_proba(estimator.decision_function(x(group)).reshape(-1, 1))[:, 1]
            for group in (calibration, test)]


def economics(records, eligible):
    net, wins = defaultdict(lambda: [0., 0]), defaultdict(lambda: [0, 0])
    hit_n = hits = unknown = 0
    total = high_water = drawdown = 0.
    times = []
    winners, losers = [], []
    entries = defaultdict(int)
    for r in records:
        tk = r["ticker"]
        total += r["lower"]
        high_water = max(high_water, total)
        drawdown = max(drawdown, high_water - total)
        net[tk][0] += r["lower"]
        net[tk][1] += 1
        wins[tk][0] += r["net"] is not None and r["net"] > 0
        wins[tk][1] += 1
        entries[r["entry"]] += 1
        unknown += r["net"] is None
        if r["net"] is not None and r["net"] != 0:
            (winners if r["net"] > 0 else losers).append(r["net"])
        hit_n += r["hit"] is not None
        hits += r["hit"] is True
        if r["time_hit"] is not None:
            times.append(r["time_hit"])
    n = len(records)
    profitable = sum(value[0] for value in wins.values())
    return {"eligible": eligible, "selected": n, "markets": len(net), "coverage": n / eligible if eligible else None,
            "entry_counts": dict(entries), "pnl_unresolved": unknown, "verified_hits": hits,
            "verified_target_labels": hit_n, "profitable_calls": profitable,
            "average_win": float(np.mean(winners)) if winners else None,
            "average_loss": float(np.mean(losers)) if losers else None,
            "profitable_fraction_bounds": [profitable / n, (profitable + unknown) / n] if n else None,
            "profit_fraction_lower_bound_ci95": cluster_ci(wins), "lower_net_per_call": total / n if n else None,
            "lower_net_per_eligible": total / eligible if eligible else None, "lower_net_ci95": cluster_ci(net),
            "max_drawdown_lower_path": drawdown, "median_seconds_given_hit": float(np.median(times)) if times else None}


def reports(splits, *, include_flow=False, verified_flow=False):
    train, cal, test = splits
    if not train or not cal or not test:
        return {"status": "INSUFFICIENT_COHORT", "split_rows": [len(group) for group in splits]}
    rates = defaultdict(lambda: [1, 2])
    for row in train:
        if row["net"] is not None:
            rates[row["band"]][0] += row["net"] > 0
            rates[row["band"]][1] += 1
    base = [rates[r["band"]][0] / rates[r["band"]][1] for r in test]
    forecasts = {"band_base_rate": (None, base)}
    families = dict(FEATURES)
    if verified_flow:
        families["verified_flow"] = (*FEATURES["transitions"], *FLOW_FEATURES)
    for name, fields in families.items():
        if (predictions := train_predict(train, cal, test, fields)) is not None:
            forecasts[name] = predictions
    result = {}
    for band in BANDS:
        later = [(i, row) for i, row in enumerate(test) if row["band"] == band]
        seen = [(i, row["net"] > 0) for i, row in later if row["net"] is not None]
        out = {"unconditional": economics([row for _, row in later], len(later)), "candidates": {}}
        for name, (cal_probs, probs) in forecasts.items():
            p, y = [float(probs[i]) for i, _ in seen], [actual for _, actual in seen]
            paired = defaultdict(lambda: [0., 0])
            for i, actual in seen:
                totals = paired[test[i]["ticker"]]
                totals[0] += float((probs[i] - actual) ** 2 - (base[i] - actual) ** 2)
                totals[1] += 1
            model = {"verified": len(p), "brier": float(np.mean(np.square(np.subtract(p, y)))) if p else None,
                     "brier_delta_vs_band_baseline_ci95": cluster_ci(paired),
                     "calibration": contract.reliability(p, y), "thresholds": {}}
            if cal_probs is not None:
                for cutoff in THRESHOLDS:
                    eligible_cal = [row for row in cal if row["band"] == band]
                    candidates = [r for p, r in zip(cal_probs, cal) if p >= cutoff and r["band"] == band]
                    stats = economics(candidates, len(eligible_cal))
                    ci = stats["lower_net_ci95"]
                    gate = stats["markets"] >= hazard.MIN_MARKETS and ci is not None and ci[0] > 0
                    selected = [r for i, r in later if probs[i] >= cutoff] if gate else []
                    model["thresholds"][str(cutoff)] = {"positive_calibration_gate": gate,
                                                        "calibration": stats, "later": economics(selected, len(later))}
            out["candidates"][name] = model
        result[band] = out
    output = {"status": "DEVELOPMENT_ONLY", "split_rows": [len(group) for group in splits], "bands": result}
    if include_flow:
        covered = [[r for r in group if all(k in r["features"] for k in FLOW_FEATURES)] for group in splits]
        output["flow_matched_subset"] = reports(covered, verified_flow=True)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--grid", action="store_true")
    parser.add_argument("--delay", choices=DELAYS, type=int)
    parser.add_argument("--horizon", choices=HORIZONS, type=int)
    parser.add_argument("--objective", choices=OBJECTIVES, type=int)
    parser.add_argument("--exit-policy", choices=EXIT_POLICIES)
    parser.add_argument("--entry-band", choices=BANDS,
                        help="separate counterfactual for one band; never combine positions across band runs")
    args = parser.parse_args()
    selected = (args.delay, args.horizon, args.objective, args.exit_policy)
    if (args.grid and any(value is not None for value in selected)) or (not args.grid and None in selected):
        parser.error("use --grid or specify all four single-cell arguments")
    cases = list(product(DELAYS, HORIZONS, OBJECTIVES, EXIT_POLICIES)) if args.grid else [selected]
    by_delay = {d: [case for case in cases if case[0] == d] for d in {case[0] for case in cases}}
    try:
        sha = hashlib.sha256((args.bundle / "manifest.json").read_bytes()).hexdigest()
        if sha != args.manifest_sha256:
            raise ValueError("manifest digest differs from the private handoff")
        intake = audit(args.bundle)
        flow = load_verified_flow(args.bundle / "books.csv.gz") if "books.csv.gz" in intake["files_verified"] else None
        cut = [contract.epoch(t) for t in (contract.TRAIN_START, contract.CALIBRATION_START,
                                           contract.TEST_START, contract.TEST_END)]
        groups = {case: [[], [], []] for case in cases}
        for market in markets([args.bundle / "kalshi.jsonl.gz"], contract.TRAIN_START, contract.TEST_END):
            opened = contract.epoch(market["opens_at"])
            slot = next((i for i, (a, b) in enumerate(zip(cut, cut[1:])) if a <= opened and opened + 900 < b), None)
            if slot is None:
                continue
            for delay, variants in by_delay.items():
                for context, rows, times, fees, fill in opportunities(market, delay, flow, only_band=args.entry_band):
                    for case in variants:
                        _, horizon, objective, policy = case
                        result = replay(context, rows, times, fees, fill, horizon, objective, delay, policy)
                        if result is not None:
                            groups[case][slot].append(result)
        output = []
        for (delay, horizon, objective, policy), splits in groups.items():
            for group in splits:
                group.sort(key=lambda r: (r["opened"], r["decision"]))
            output.append({"delay": delay, "horizon": horizon, "objective": objective, "exit_policy": policy,
                           **reports(splits, include_flow=flow is not None)})
    except (KeyError, TypeError, ValueError, OSError) as exc:
        parser.error(str(exc))
    report = {"cells": output} if args.grid else output[0]
    print(json.dumps({"manifest_sha256": sha, "entry_band_counterfactual": args.entry_band, **report},
                     allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
