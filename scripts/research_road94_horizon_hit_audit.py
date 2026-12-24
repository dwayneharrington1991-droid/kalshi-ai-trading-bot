"""Check per-horizon displayed bid touches on an audited research packet."""
from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import Counter
import json
from pathlib import Path

from research_engine_c_streamed import preflight
from research_road90 import phase_quotes
from research_road90_official_settlement import iso_epoch
from research_road90_phase2_master_runner import _num, _pinned
from research_road94_kalshi_intake import audit
from research_scalp_execution_audit import MAX_AGE, price
from research_sledgehammer_cohort import registry, utc_now


def target_touch(rows, times, side, decision, horizon, target):
    """Return True on an observed touch, False on complete coverage, else None."""
    if not _num(target) or not 0 < target < 1 or not 0 <= decision < decision + horizon < 900:
        return None
    deadline = decision + horizon
    before = bisect_right(times, decision)
    last = decision
    complete = before > 0 and price(rows[before - 1], side, decision) is not None
    if complete:
        last = rows[before - 1]["receipt_t"]
    for row in rows[before:bisect_right(times, deadline)]:
        bid = price(row, side, row["t"])
        if bid is None or row["receipt_t"] <= decision:
            continue
        if bid >= target - 1e-9:
            return True
        complete = complete and row["receipt_t"] - last <= MAX_AGE
        last = max(last, row["receipt_t"])
    return False if complete and deadline - last <= MAX_AGE else None


def summarize(markets, evidence):
    counts = Counter()
    for market in markets:
        opening = iso_epoch(market["opens_at"])
        rows = market["rows"]
        times = [r["t"] for r in rows]
        predictions = evidence[market["ticker"]]["predictions"]
        for pred in predictions:
            outcome = target_touch(rows, times, pred["side"], pred["decision_at"] - opening,
                                   pred["horizon"], pred.get("target_price"))
            key = f'{pred["model"]}/{pred["side"]}/{pred["horizon"]}'
            counts[key, {True: "touch", False: "no_touch", None: "unresolved"}[outcome]] += 1
    return {key: {state: counts[key, state] for state in ("touch", "no_touch", "unresolved")}
            for key in sorted({key for key, _ in counts})}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--phase", choices=("fit", "calibration", "prospective"), required=True)
    for name in ("registry", "quotes", "evidence"):
        p.add_argument("--" + name, required=True, type=Path)
        p.add_argument("--" + name + "-sha256", required=True)
    args = p.parse_args()
    preflight()
    audit(args, utc_now())
    plan = registry(args.registry, args.registry_sha256)
    evidence = json.loads(_pinned(args.evidence, args.evidence_sha256, 32 * 1024 * 1024))["markets"]
    quotes = phase_quotes(args.quotes, args.quotes_sha256, plan, args.phase)
    print(json.dumps({"scope": "DISPLAYED_BID_TOUCH_ONLY", "results": summarize(quotes, evidence)}, sort_keys=True))


if __name__ == "__main__":
    main()
