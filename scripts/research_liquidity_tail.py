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


def statistics(records):
    observed = [r["net"] for r in records if r["net"] is not None]
    negatives = [net for net in observed if net < 0]
    return {"matched_opportunities": len(records), "verified_economic_rows": len(observed),
            "unknown_paths": len(records) - len(observed), "verified_wins": sum(value > 0 for value in observed),
            "verified_losses": len(negatives), "verified_losses_10c_or_more": sum(value <= -.10 for value in negatives),
            "mean_verified_loss": sum(negatives) / len(negatives) if negatives else None,
            "conservative_mean_net": sum(r["lower"] for r in records) / len(records) if records else None,
            "entry_statuses": dict(Counter(r["entry"] for r in records))}


def compare(tape, delay):
    control, candidate = [], []
    paired = defaultdict(lambda: [0., 0])
    for market in tape:
        for sample, rows, times, fm, entry in opportunities(market, delay):
            if sample["band"] == "66-70":
                continue
            a = replay(sample, rows, times, fm, entry, 120, 3, delay, "target_with_deterioration")
            b = replay(sample, rows, times, fm, entry, 120, 3, delay, "target_with_deterioration",
                       confirm_deterioration=lambda i: confirms(rows, times, sample["side"], i))
            if a is None or b is None:
                continue
            control.append(a)
            candidate.append(b)
            per_market = paired[sample["ticker"]]
            per_market[0] += b["lower"] - a["lower"]
            per_market[1] += 1
    return {"markets": len(paired), "control": statistics(control), "liquidity_confirmation": statistics(candidate),
            "paired_conservative_net_delta95": cluster_ci(paired)}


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
