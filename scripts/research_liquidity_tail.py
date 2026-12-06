"""Prospective-only matched replay of a displayed-depth confirmation exit."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

from research_lower_price_scalps import DELAYS, asof_quote, opportunities, replay
from research_scalp import SIDES
from research_sledgehammer_cohort import market_stream, pinned_json, protocol_digest, registry, utc_now
from research_xex import cluster_ci


def protocol_sha256():
    return protocol_digest(Path(__file__).name, "research_lower_price_scalps.py", "research_scalp_execution_audit.py",
                           "research_sledgehammer_cohort.py", "research_scalp_adaptive_targets.py", "research_scalp.py")


def confirms(rows, times, side, index):
    """Confirm a deterioration candidate with contemporaneous passive-depth loss."""
    t = times[index]
    earlier, current = (asof_quote(rows, times, side, cutoff) for cutoff in (t - 10, t))
    if earlier is None or current is None:
        return False
    prior_bid, prior_ask, _, old = earlier
    bid, ask, _, new = current
    size_key = SIDES[side][3]
    return (new[size_key] <= old[size_key] * .50
            and ask - bid >= prior_ask - prior_bid + .02 - 1e-9)


def confirms_reversal(rows, times, side, index):
    """Check a sustained bid decline paired with two-sided imbalance reversal."""
    t = times[index]
    book = [asof_quote(rows, times, side, cutoff) for cutoff in (t - 20, t - 10, t)]
    if any(quote is None for quote in book):
        return False
    earlier, middle, final = book
    return earlier[2] >= .20 and final[2] <= -.20 and earlier[0] > middle[0] > final[0]


def statistics(records):
    observed = [r["net"] for r in records if r["net"] is not None]
    negatives = [net for net in observed if net < 0]
    balance = peak = drawdown = 0.
    for record in records:
        balance += record["lower"]
        peak = max(balance, peak)
        drawdown = max(drawdown, peak - balance)
    return {"matched_opportunities": len(records), "verified_economic_rows": len(observed),
            "unknown_paths": len(records) - len(observed), "verified_wins": sum(value > 0 for value in observed),
            "verified_losses": len(negatives), "verified_losses_10c_or_more": sum(value <= -.10 for value in negatives),
            "mean_verified_loss": sum(negatives) / len(negatives) if negatives else None,
            "conservative_mean_net": sum(r["lower"] for r in records) / len(records) if records else None,
            "max_conservative_realized_drawdown": drawdown if records else None,
            "entry_statuses": dict(Counter(r["entry"] for r in records))}


def compare(tape, delay):
    policies = {"control": None, "liquidity_confirmation": confirms, "reversal_confirmation": confirms_reversal}
    results = {key: [] for key in policies}
    paired = {key: defaultdict(lambda: [0., 0]) for key in policies if key != "control"}
    for market in tape:
        for sample, rows, times, fm, entry in opportunities(market, delay):
            if sample["band"] == "66-70":
                continue
            found = {}
            for name, predicate in policies.items():
                confirm = None if predicate is None else (
                    lambda i, fn=predicate: fn(rows, times, sample["side"], i)
                )
                found[name] = replay(sample, rows, times, fm, entry, 120, 3, delay, "target_with_deterioration",
                                     confirm_deterioration=confirm)
            if any(record is None for record in found.values()):
                continue
            for name, record in found.items():
                results[name].append(record)
                if name != "control":
                    cluster = paired[name][sample["ticker"]]
                    cluster[0] += record["lower"] - found["control"]["lower"]
                    cluster[1] += 1
    return {"markets": len(paired["liquidity_confirmation"]),
            **{name: statistics(records) for name, records in results.items()},
            "paired_conservative_net_delta95": {name: cluster_ci(series) for name, series in paired.items()}}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for field in ("registry", "prospective"):
        ap.add_argument(f"--{field}", type=Path, required=True)
        ap.add_argument(f"--{field}-sha256", required=True)
    args = ap.parse_args()
    try:
        plan = registry(args.registry, args.registry_sha256)
        if pinned_json(args.registry, plan.digest).get("liquidity_tail_protocol_sha256") != protocol_sha256():
            raise ValueError("liquidity exit protocol must be registered independently")
        window = plan.spans["prospective"]
        if utc_now() < window[1]:
            raise ValueError("prospective outcomes are still sealed")
        out = {d: compare(market_stream(args.prospective, args.prospective_sha256, window), d) for d in DELAYS}
        print(json.dumps({"status": "PROSPECTIVE_EVALUATED", "reports_by_delay": out}, allow_nan=False))
    except (OSError, TypeError, ValueError, KeyError) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
