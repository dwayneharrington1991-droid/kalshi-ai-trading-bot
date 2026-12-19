"""Offline scoring of immutable multi-horizon Kalshi bid-path forecasts."""
from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

from registry_fingerprints import closure
from research_engine_c_streamed import preflight
from research_road90 import phase_quotes
from research_road90_official_settlement import iso_epoch
from research_road90_phase2_master_runner import _json_bytes, _new_file, _num, _pinned
from research_road90_reversal_events import continuous_points, reversals
from research_road94_horizon_precursors import DELAYS, HORIZONS
from research_road94_kalshi_intake import audit
from research_scalp import exit_net
from research_scalp_execution_audit import ARRIVAL_WINDOW, MAX_AGE, first_order_quote, price
from research_sledgehammer_cohort import registry, utc_now

MIN_EDGE = .20
MAX_ENTRY = .70
STOP_MOVE = .05


@dataclass(frozen=True)
class Result:
    status: str
    net: float | None = None
    hit_seconds: float | None = None


def high_upside(ask, target):
    return 0 < ask <= MAX_ENTRY and target - ask >= max(MIN_EDGE, ask / 2) - 1e-9


def replay(rows, times, side, decision, locked, horizon, ask, target, multiplier, delay, slippage,
           *, early_exit=True):
    """Score a one-contract quote scenario and preserve missing executable observations."""
    deadline = decision + horizon
    if not high_upside(ask, target):
        return Result("ineligible")
    arrival = locked + delay
    if arrival >= deadline:
        return Result("too_late", 0.)
    fill = first_order_quote(rows, times, side, arrival, min(arrival + ARRIVAL_WINDOW, deadline), entry=True)
    if fill is None:
        return Result("entry_unobserved")
    entered, ask_now = fill
    if ask_now + slippage > ask + 1e-9:
        return Result("entry_repriced", 0.)
    paid = ask_now + slippage
    previous = entered
    for i in range(bisect_right(times, entered), bisect_right(times, deadline)):
        row = rows[i]
        bid = price(row, side, times[i])
        if bid is None:
            continue
        if row["receipt_t"] > previous + MAX_AGE:
            return Result("path_unobserved")
        previous = max(previous, row["receipt_t"])
        if not early_exit or not (bid >= target or bid <= paid - STOP_MOVE):
            continue
        exit_ready = times[i] + delay
        if exit_ready > deadline:
            continue
        exit_quote = first_order_quote(rows, times, side, exit_ready, min(deadline, exit_ready + ARRIVAL_WINDOW))
        if exit_quote is None:
            return Result("exit_unobserved")
        exited, new_bid = exit_quote
        # A quote after a gap does not prove the barrier survived the manual reaction.
        last = previous
        for j in range(i + 1, bisect_right(times, exited)):
            if price(rows[j], side, times[j]) is not None:
                receipt = rows[j]["receipt_t"]
                if receipt > last + MAX_AGE:
                    return Result("exit_unobserved")
                last = max(last, receipt)
        realized_bid = new_bid - slippage
        if realized_bid <= 0:
            return Result("exit_unobserved")
        hit = bid >= target and realized_bid >= target
        status = "target" if hit else "target_repriced" if bid >= target else "downside"
        return Result(status, exit_net(realized_bid, paid, multiplier), exited - decision if hit else None)
    idx = bisect_right(times, deadline) - 1
    if previous + MAX_AGE < deadline or idx < 0:
        return Result("path_unobserved")
    bid = price(rows[idx], side, deadline, after=deadline - MAX_AGE)
    if bid is None or bid <= slippage:
        return Result("exit_unobserved")
    return Result("deadline", exit_net(bid - slippage, paid, multiplier))


def candidate_values(pred):
    ask, target, probability, estimate = (
        pred.get(k) for k in ("entry_limit", "target_price", "target_hit_probability", "time_to_target_s"))
    if (not all(_num(v) for v in (ask, target, probability, estimate))
            or not 0 < ask < target < 1 or not 0 <= probability <= 1 or not 0 < estimate <= pred["horizon"]):
        raise ValueError("forecast lacks price, probability or timing evidence")
    return ask, target, probability, estimate


def score_market(market, evidence, slippage):
    opening = iso_epoch(market["opens_at"])
    rows = market["rows"]
    times = [row["t"] for row in rows]
    onset = {side: [event for segment in continuous_points(rows, side) for event in reversals(segment)]
             for side in ("UP", "DOWN")}
    for pred in evidence["predictions"]:
        h = pred["horizon"]
        if h not in HORIZONS:
            continue
        ask, target, probability, estimate = candidate_values(pred)
        at, lock = pred["decision_at"] - opening, pred["locked_at"] - opening
        side = pred["side"]
        if not high_upside(ask, target):
            continue
        point = bisect_right(times, at) - 1
        bid_at_lock = price(rows[point], side, at, entry=True) if point >= 0 else None
        if bid_at_lock is None:
            for delay in DELAYS:
                missing = Result("decision_quote_unobserved")
                yield (pred["model"], h, delay), (market["ticker"], missing, missing, probability, estimate, None, None)
            continue
        if abs(ask - bid_at_lock) > 1e-8:
            raise ValueError("immutable entry differs from the observed decision quote")
        events = onset[side]
        developing = any(event.onset <= at < event.confirmed + 15 for event in events)
        next_event = next((event for event in events if lock < event.onset <= at + h
                           and event.confirmed <= at + h), None)
        for delay in DELAYS:
            args = rows, times, side, at, lock, h, ask, target, market["fee_multiplier"], delay, slippage
            actual = replay(*args)
            baseline = replay(*args, early_exit=False)
            usable = (next_event.onset - lock - delay if next_event is not None and not developing else None)
            event_id = (market["ticker"], side, next_event.onset) if usable is not None and usable >= 10 else None
            yield (pred["model"], h, delay), (market["ticker"], actual, baseline, probability, estimate, usable, event_id)


def summarize(data):
    counts = Counter(result.status for _, result, *_ in data)
    matched = [(actual.net, baseline.net) for _, actual, baseline, *_ in data
               if actual.net is not None and baseline.net is not None]
    observed = [(result, probability) for _, result, _, probability, *_ in data
                if result.net is not None]
    qualified = [row for row in data if row[3] >= .94]
    calls = []
    used = set()
    for row in qualified:
        if row[0] not in used:
            used.add(row[0])
            calls.append(row)
    hits = sum(row[1].status == "target" for row in calls)
    resolved_net = [result.net for _, result, *_ in data if result.net is not None]
    all_events = {row[-1] for row in data if row[-1] is not None}
    caught_events = {row[-1] for row in calls if row[-1] is not None}
    return {"candidate_rows": len(data), "markets": len({row[0] for row in data}), "outcomes": dict(counts),
            "scored_net_rows": len(resolved_net), "matched_exit_rows": len(matched),
            "mean_target_policy_net_dollars": sum(x[0] for x in matched) / len(matched) if matched else None,
            "mean_deadline_control_net_dollars": sum(x[1] for x in matched) / len(matched) if matched else None,
            "resolved_brier": sum((p - (r.status == "target"))**2 for r, p in observed) / len(observed)
                              if observed else None,
            "mean_time_to_target_abs_error_s": average(abs(result.hit_seconds - estimate)
                                                       for _, result, _, _, estimate, *_ in data
                                                       if result.hit_seconds is not None),
            "qualified_warnings": len(calls), "qualified_target_hits": hits,
            "qualified_precision_all_warnings": hits / len(calls) if calls else None,
            "qualified_unresolved": sum(row[1].net is None for row in calls),
            "qualified_market_coverage": len(calls) / len({row[0] for row in data}),
            "qualified_usable_lead_ge_10s": len(caught_events),
            "eligible_events_within_candidate_ledger": len(all_events),
            "reversal_recall_within_candidate_ledger": len(caught_events) / len(all_events) if all_events else None,
            "median_usable_lead_s": median(lead for *_, lead, _ in calls if lead is not None and lead >= 0)}


def median(values):
    ordered = sorted(values)
    n = len(ordered)
    return (ordered[(n - 1) // 2] + ordered[n // 2]) / 2 if n else None


def average(values):
    values = list(values)
    return sum(values) / len(values) if values else None


def protocol_sha256():
    return sha256(_json_bytes(closure((Path(__file__).stem,)))).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for item in ("registry", "quotes", "evidence"):
        parser.add_argument(f"--{item}", type=Path, required=True)
        parser.add_argument(f"--{item}-sha256", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.phase = "prospective"
    preflight()
    if args.out.exists():
        raise FileExistsError(args.out)
    plan = registry(args.registry, args.registry_sha256)
    reg = json.loads(_pinned(args.registry, plan.digest, 128 * 1024))
    spec = reg["road94_multihorizon"]
    if spec["protocol_sha256"] != protocol_sha256():
        raise ValueError("research protocol digest differs from the frozen registry")
    slippage = spec["slippage_fraction_per_fill"]
    if not _num(slippage) or not 0 <= slippage <= .05:
        raise ValueError("invalid frozen slippage")
    verified = audit(args, utc_now())
    records = json.loads(_pinned(args.evidence, args.evidence_sha256, 32 * 1024 * 1024))["markets"]
    metrics = defaultdict(list)
    for market in phase_quotes(args.quotes, args.quotes_sha256, plan, args.phase):
        record = records[market["ticker"]]
        ordered = sorted(record["predictions"], key=lambda p: (p["decision_at"], p["side"], p["model"]))
        for key, value in score_market(market, {**record, "predictions": ordered}, slippage):
            metrics[key].append(value)
    results = {"/".join(map(str, key)): summarize(value) for key, value in sorted(metrics.items())}
    _new_file(args.out, _json_bytes({"scope": "kalshi_quote_simulation_no_orders", "intake": verified,
                                    "evidence_sha256": args.evidence_sha256, "registry_sha256": plan.digest,
                                    "slippage_fraction_per_fill": slippage, "results": results}))


if __name__ == "__main__":
    main()
