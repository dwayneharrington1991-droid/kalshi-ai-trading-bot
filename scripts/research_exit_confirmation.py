"""Compare an executable deterioration exit with causal midpoint confirmation."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

import research_contract_price as contract
from research_lower_price_scalps import DELAYS, asof_quote, economics, opportunities, replay
from research_scalp3_tpx import markets
from research_sledgehammer_cohort import market_stream, pinned_json, protocol_digest, registry, utc_now
from research_xex import cluster_ci
from verify_sledgehammer_development import audit


def confirms(rows, times, side, index):
    """Require two consecutive midpoint declines, with no later quotes available."""
    now = times[index]
    quotes = [asof_quote(rows, times, side, now - lag) for lag in (20, 10, 0)]
    if any(q is None for q in quotes):
        return False
    inputs = [(q[0] + q[1]) / 2 for q in quotes]
    return min(a - b for a, b in zip(inputs, inputs[1:])) > 1e-9


def compare(tape, delay):
    base, confirmed = [], []
    outcomes = Counter()
    paired, pessimistic = defaultdict(lambda: [0., 0]), defaultdict(lambda: [0., 0])
    for market in tape:
        for context, rows, times, fees, entry in opportunities(market, delay):
            if context["band"] != "20-40":
                continue
            a = replay(context, rows, times, fees, entry, 120, 5, delay, "target_with_deterioration")
            b = replay(context, rows, times, fees, entry, 120, 5, delay, "target_with_deterioration",
                       confirm_deterioration=lambda i: confirms(rows, times, context["side"], i))
            if a is None or b is None:
                continue
            ticker = context["ticker"]
            base.append(a)
            confirmed.append(b)
            # If the baseline exit is unknown, its feasible upper bound is a
            # gross dollar less entry cost. Do not credit an unknown comparator.
            pessimistic[ticker][0] += b["lower"] - (a["net"] if a["net"] is not None else 1 + a["lower"])
            pessimistic[ticker][1] += 1
            if a["net"] is None or b["net"] is None:
                outcomes["unresolved_pairs"] += 1
                continue
            paired[ticker][0] += b["net"] - a["net"]
            paired[ticker][1] += 1
            outcomes["verified_pairs"] += 1
            outcomes["baseline_profitable_lost"] += a["net"] > 0 and b["net"] <= 0
            outcomes["confirmed_profitable_gain"] += b["net"] > 0 and a["net"] <= 0
            outcomes["baseline_target_lost"] += a["hit"] is True and b["hit"] is not True
            outcomes["confirmed_target_gain"] += b["hit"] is True and a["hit"] is not True
    return {"baseline": economics(base, len(base)), "midpoint_confirmed": economics(confirmed, len(base)),
            "identical_entry_outcomes": dict(outcomes), "paired_verified_delta95": cluster_ci(paired),
            "pessimistic_delta95": cluster_ci(pessimistic)}


def protocol_sha256():
    return protocol_digest(Path(__file__).name, "research_sledgehammer_cohort.py", "research_lower_price_scalps.py",
                           "research_scalp_adaptive_targets.py", "research_scalp_execution_audit.py", "research_scalp.py",
                           "scalp_targets.py", "research_scalp3_tpx.py", "research_contract_price.py", "research_xex.py")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("bundle", type=Path)
    ap.add_argument("--manifest-sha256", required=True)
    ap.add_argument("--registry", type=Path)
    ap.add_argument("--registry-sha256")
    args = ap.parse_args()
    if bool(args.registry) != bool(args.registry_sha256):
        ap.error("supply both prospective registry arguments or neither")
    if args.registry:
        plan = registry(args.registry, args.registry_sha256)
        window = plan.spans["prospective"]
        if utc_now() < window[1]:
            ap.error("prospective phase is still sealed")
        if pinned_json(args.registry, args.registry_sha256).get("exit_protocol_sha256") != protocol_sha256():
            ap.error("exit protocol differs from the frozen registry")
        print(json.dumps({"status": "PROSPECTIVE_EVALUATED", "protocol_sha256": protocol_sha256(),
                          "delays": {d: compare(market_stream(args.bundle, args.manifest_sha256, window), d)
                                     for d in DELAYS}}, indent=2, allow_nan=False))
        return
    manifest = pinned_json(args.bundle / "manifest.json", args.manifest_sha256)
    audit(args.bundle)

    def later():
        for market in markets([args.bundle / "kalshi.jsonl.gz"], contract.TEST_START, manifest["until_exclusive"]):
            if contract.epoch(market["closes_at"]) < contract.epoch(contract.TEST_END):
                yield market

    print(json.dumps({"status": "EXPLORATORY_REUSED_COHORT",
                      "delays": {d: compare(later(), d) for d in DELAYS}}, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
