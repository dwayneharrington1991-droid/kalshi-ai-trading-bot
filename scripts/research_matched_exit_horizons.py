"""Matched development replay of fixed-time, stop and deterioration exits."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path

from registry_fingerprints import closure
from research_lower_price_scalps import DELAYS, economics, opportunities, replay
from research_master_coordination import BANDS, entry_bands, guard_cohort
from research_scalp_execution_audit import ARRIVAL_WINDOW, first_order_quote
from research_sledgehammer_cohort import market_stream, pinned_json, registry, utc_now
from research_xex import cluster_ci
from scalp_targets import PREFERRED_MAX_ASK


HORIZONS = (60, 120, 180, 210, 240, 270, 300)
POLICIES = {"fixed_time": "fixed_time", "fixed_target": "target_table",
            "target_with_stop": "target_with_stop", "target_with_deterioration": "target_with_deterioration"}
OBJECTIVE_CENTS = 3


def protocol_sha256():
    sources = json.dumps(closure((Path(__file__).stem,)), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(sources.encode("ascii")).hexdigest()


def history(market, groups):
    for delay in DELAYS:
        for sample, rows, times, multiplier, entry in opportunities(market, delay):
            ask = sample["ask"]
            if ask > PREFERRED_MAX_ASK:
                continue
            if ask > .65:
                continue
            ticker, side, decision = (sample[key] for key in ("ticker", "side", "decision"))
            band = str(entry_bands([ask])[0])
            persistence = ask - sample["features"]["spread"]
            for horizon in HORIZONS:
                arrival = decision + horizon + delay
                if arrival + ARRIVAL_WINDOW >= 900:
                    raise ValueError("exit observation window crosses contract close")
                quote = first_order_quote(rows, times, side, arrival, arrival + ARRIVAL_WINDOW)
                scores = {name: replay(sample, rows, times, multiplier, entry, horizon, OBJECTIVE_CENTS,
                                       delay, policy) for name, policy in POLICIES.items()}
                if any(score is None for score in scores.values()):
                    raise ValueError("entry does not support the fixed net objective")
                groups[delay, horizon, band].append((ticker, persistence, quote, scores))


def summarize(group):
    by_policy = {}
    for policy in POLICIES:
        selected = [row[3][policy] for row in group]
        stats = economics(selected, len(group))
        stats["observed_losses_at_least_10c"] = sum(record["net"] is not None and record["net"] <= -.10
                                                   for record in selected)
        shared = defaultdict(lambda: [0., 0])
        lost_winners = avoided_losses = 0
        for ticker, _, _, scores in group:
            candidate, baseline = scores[policy], scores["fixed_target"]
            if candidate["net"] is not None and baseline["net"] is not None:
                shared[ticker][0] += candidate["net"] - baseline["net"]
                shared[ticker][1] += 1
                lost_winners += candidate["net"] <= 0 < baseline["net"]
                avoided_losses += baseline["net"] <= -.10 < candidate["net"]
        stats["matched_observed_net_delta_ci95"] = cluster_ci(shared)
        count = sum(item[1] for item in shared.values())
        stats["matched_observed_count"] = count
        stats["matched_observed_net_delta"] = (sum(item[0] for item in shared.values()) / count if count else None)
        stats["matched_lost_winners"] = lost_winners
        stats["matched_avoided_losses_at_least_10c"] = avoided_losses
        by_policy[policy] = stats
    errors = [abs(quote[1] - bid) for _, bid, quote, _ in group if quote is not None]
    return {"opportunities": len(group), "exit_bid_observed": len(errors),
            "persistence_mae": sum(errors) / len(errors) if errors else None, "policies": by_policy}


def report(markets):
    groups = defaultdict(list)
    for market in markets:
        history(market, groups)
    return {f"{delay}s/{horizon}s/{band}": summarize(groups[delay, horizon, band])
            for delay in DELAYS for horizon in HORIZONS for band in BANDS}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", required=True, type=Path)
    parser.add_argument("--registry-sha256", required=True)
    parser.add_argument("--calibration", required=True, type=Path)
    parser.add_argument("--manifest-sha256", required=True)
    args = parser.parse_args()
    try:
        plan = registry(args.registry, args.registry_sha256)
        guard_cohort(plan)
        if pinned_json(args.registry, plan.digest)["matched_exit_horizons_sha256"] != protocol_sha256():
            raise ValueError("the exact horizon replay code must be registered")
        start, end = plan.spans["calibration"]
        if not max(plan.frozen, end) <= utc_now() < plan.spans["prospective"][0]:
            raise ValueError("replay reads mature development only during its registered gap")
        result = report(market_stream(args.calibration, args.manifest_sha256, (start, end)))
        print(json.dumps({"status": "DEVELOPMENT_FIXED_RULE_REPLAY", "objective_cents": OBJECTIVE_CENTS,
                          "cohort": plan.digest, "cells": result}, allow_nan=False))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
