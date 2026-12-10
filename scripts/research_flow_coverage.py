"""Reconcile actual receipt-window and feature availability on the historical export."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

import research_contract_price as contract
from research_lower_price_scalps import FEATURES, FLOW_FEATURES, load_verified_flow, opportunities
from research_scalp3_tpx import markets
from research_sledgehammer_cohort import pinned_json
from verify_sledgehammer_development import audit


def flow_audit(root, manifest_sha):
    manifest = pinned_json(root / "manifest.json", manifest_sha)
    intake = audit(root)
    if "books.csv.gz" not in intake["files_verified"]:
        raise ValueError("verified books export required")
    flow = load_verified_flow(root / "books.csv.gz")
    cut = [contract.epoch(x) for x in (contract.TRAIN_START, contract.CALIBRATION_START, contract.TEST_START, contract.TEST_END)]
    names = ("fit", "calibration", "later_development")
    reports = {k: Counter() for k in names}
    reasons = {k: defaultdict(Counter) for k in names}
    missing = {k: Counter() for k in names}
    receipts = {k: {venue: sum(a <= t < b for t in series.times) for venue, series in flow.items()}
                for k, (a, b) in zip(names, zip(cut, cut[1:]))}
    for market in markets([root / "kalshi.jsonl.gz"], manifest["since"], manifest["until_exclusive"]):
        opened = contract.epoch(market["opens_at"])
        slot = next((k for k, (a, b) in zip(names, zip(cut, cut[1:])) if a <= opened and opened + 900 < b), None)
        if slot is None:
            continue
        for context, *_ in opportunities(market, 5, flow):
            reports[slot]["decisions"] += 1
            features = context["features"]
            reports[slot]["two_venue_flow"] += all(key in features for key in FLOW_FEATURES)
            at = opened + context["decision"]
            for venue, series in flow.items():
                for name, start, end in (("prior_20s", at - 30, at - 10), ("recent_10s", at - 10, at)):
                    _, reason = series.inspect_pressure(start, end)
                    reasons[slot][f"{venue}.{name}"][reason] += 1
            missing[slot].update(key for key in (*FEATURES["transitions"], *FLOW_FEATURES) if key not in features)
    return {"status": "EXPLORATORY_REUSED_COHORT", "receipts": receipts, "decisions": reports,
            "window_failures": reasons, "missing_features": missing}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("bundle", type=Path)
    ap.add_argument("--manifest-sha256", required=True)
    args = ap.parse_args()
    print(json.dumps(flow_audit(args.bundle, args.manifest_sha256), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
