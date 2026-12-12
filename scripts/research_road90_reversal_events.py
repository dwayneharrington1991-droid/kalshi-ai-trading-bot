"""Receipt-time onset and advance-warning benchmark for executable contract bids."""
import argparse
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from registry_fingerprints import closure
from research_engine_c_streamed import preflight
from research_lower_price_scalps import DELAYS, economics
from research_master_coordination import guard_cohort
from research_road90 import fit_predict, phase_quotes, scores
from research_scalp import SIDES, exit_net, fee
from research_scalp_execution_audit import ARRIVAL_WINDOW, MAX_AGE, first_order_quote, price
from research_sledgehammer_cohort import pinned_json, registry, utc_now

HORIZONS = (5, 10, 15, 20, 30, 45, 60, 120)
CONFIRM_S = 10
LOOKBACK_S = 30
COOLDOWN_S = 15
CUTS = (.50, .65, .80)
MIN_MARKETS = 30
NEW_RECORDING_START = datetime.fromisoformat("2026-12-17T18:00:00+00:00").timestamp()


@dataclass(frozen=True)
class Point:
    observed: float
    received: float
    bid: float
    ask: float
    depth: float
    ask_depth: float


@dataclass(frozen=True)
class Reversal:
    onset: float
    confirmed: float


def protocol_sha256():
    files = closure((Path(__file__).stem,))
    return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode("ascii")).hexdigest()


def continuous_points(rows, side):
    _, ask_size, _, bid_size = SIDES[side]
    segments, current = [], []
    for row in rows:
        t = row["t"]
        bid, ask = price(row, side, t), price(row, side, t, entry=True)
        if bid is None or ask is None:
            continue
        received = t - row["quote_age"]
        if current and received <= current[-1].received:
            continue
        if current and (received - current[-1].received > MAX_AGE or t - current[-1].observed > MAX_AGE):
            segments.append(current)
            current = []
        current.append(Point(t, received, bid, ask, float(row[bid_size]), float(row[ask_size])))
    return [*segments, current] if current else segments


def reversals(points):
    """A drawdown, followed by a distinct observed rebound and a later +2¢ confirmation."""
    events = []
    t = [p.observed for p in points]
    low = None
    onset = None
    next_eligible = -1.
    for p in points:
        if p.observed < next_eligible:
            continue
        if low is not None and p.observed - (onset if onset is not None else low.observed) > CONFIRM_S:
            low = onset = None
        if low is not None and p.bid < low.bid - 1e-9:
            low, onset = p, None
            continue
        if low is None:
            prior = points[bisect_right(t, p.observed - LOOKBACK_S):bisect_right(t, p.observed) - 1]
            if len(prior) < 3:
                continue
            peak = max(q.bid for q in prior)
            threshold = min(.02, max(.001, .25 * peak))
            if peak - p.bid >= threshold - 1e-9:
                low = p
            continue
        if onset is None and p.bid - low.bid >= .001 - 1e-9:
            onset = p.observed
        if onset is not None and p.bid - low.bid >= .02 - 1e-9 and p.observed > onset:
            events.append(Reversal(onset, p.observed))
            next_eligible = p.observed + COOLDOWN_S
            low = onset = None
    return events


def price_band(ask):
    if ask <= .001:
        return "at_most_0.1c"
    if ask <= .005:
        return "0.1_to_0.5c"
    if ask < .01:
        return "above_0.5_below_1c"
    if ask <= .10:
        return "1_to_10c"
    return "above_10c"


def official_settlement_turn(reference, settlement, decision, side, rule_sha256):
    """Separate settlement label. Requires an identified official reference and result."""
    if (side not in SIDES or len(rule_sha256) != 64 or any(c not in "0123456789abcdef" for c in rule_sha256)
            or reference["ticker"] != settlement["ticker"]
            or any(row["rule_sha256"] != rule_sha256 or row["source"] != "CF_BENCHMARKS_BRTI"
                   for row in (reference, settlement))
            or settlement["verified"] is not True or settlement["average_seconds"] != 60
            or not all(math.isfinite(x) and x > 0 for x in (reference["value"], settlement["strike"]))
            or not reference["event"] <= reference["receipt"] <= decision < settlement["close"] <= settlement["receipt"]
            or settlement["outcome"] not in SIDES or settlement["strike_type"] not in ("greater", "greater_or_equal")):
        return None
    above = (reference["value"] >= settlement["strike"] if settlement["strike_type"] == "greater_or_equal"
             else reference["value"] > settlement["strike"])
    trailing = "DOWN" if above else "UP"
    return int(settlement["outcome"] == side) if trailing == side else None


def candidate_rows(market, horizon):
    rows = market["rows"]
    times = [r["t"] for r in rows]
    if any(b <= a for a, b in zip(times, times[1:])):
        raise ValueError("duplicate or unordered quote times")
    from research_contract_price import epoch

    opened = epoch(market["opens_at"])
    end = epoch(market["closes_at"]) - opened
    if end != 900:
        raise ValueError("requires verified 15-minute close")
    ticker = market["ticker"]
    for side in SIDES:
        for serial, segment in enumerate(continuous_points(rows, side)):
            event = reversals(segment)
            times_ = [p.observed for p in segment]
            for decision in range(30, int(end - horizon - max(CONFIRM_S, max(DELAYS) + ARRIVAL_WINDOW)), 5):
                if segment[0].observed > decision - LOOKBACK_S or decision > segment[-1].observed + MAX_AGE:
                    continue
                recent = segment[bisect_right(times_, decision - LOOKBACK_S) - 1:bisect_right(times_, decision)]
                if len(recent) < 3 or decision - recent[-1].received > MAX_AGE:
                    continue
                current = recent[-1]
                after = [e for e in event if decision < e.onset <= decision + horizon]
                chosen = after[0] if after else None
                developing = any(e.onset <= decision < e.confirmed + COOLDOWN_S for e in event)
                # A known positive has enough later confirmation. A negative needs a complete follow-up.
                covered = segment[-1].observed >= decision + horizon + CONFIRM_S
                band = price_band(current.ask)
                base = (current.bid, current.ask - current.bid, np.log1p(current.depth), (end - decision) / 900)
                momentum = current.bid - recent[0].bid
                short = segment[bisect_right(times_, decision - 15) - 1]
                developing_baseline = current.ask - short.ask >= .02 - 1e-9 and current.ask_depth >= 10
                changes = np.diff([q.bid for q in recent])
                enhanced = (*base, momentum, max(q.bid for q in recent) - current.bid,
                            min(q.bid for q in recent) - current.bid, abs(changes).sum(),
                            current.depth - recent[0].depth)
                yield {"ticker": ticker, "open": opened, "side": side, "segment": serial, "decision": decision,
                       "event": chosen, "developing": developing, "band": band, "remaining": end - decision,
                       "developing_baseline": developing_baseline,
                       "ask": current.ask, "quote_features": base, "momentum": momentum, "enhanced": enhanced,
                       "labels": {"rise": int(chosen is not None)} if chosen or covered else {},
                       "rows": rows, "times": times, "multiplier": market["fee_multiplier"], "horizon": horizon}


def hypothetical(row, manual, delivery):
    start = row["decision"] + delivery + manual
    end = (row["event"].confirmed if row["event"] else row["decision"] + row["horizon"]) + delivery + manual
    multiplier = row["multiplier"]
    enter = first_order_quote(row["rows"], row["times"], row["side"], start, start + ARRIVAL_WINDOW, entry=True)
    lower = -row["ask"] - fee(row["ask"], 1, multiplier) - .01
    if enter is None:
        return None, lower, "entry_unobserved"
    if enter[1] > row["ask"] + 1e-9:
        return 0., 0., "verified_miss"
    if "rise" not in row["labels"]:
        return None, lower, "path_unobserved"
    if end <= enter[0] or end + ARRIVAL_WINDOW >= 900:
        return None, lower, "exit_window_unavailable"
    sold = first_order_quote(row["rows"], row["times"], row["side"], end, end + ARRIVAL_WINDOW)
    net = exit_net(sold[1], enter[1], multiplier) if sold is not None else None
    return net, net if net is not None else lower, "filled"


def warning_report(rows, probabilities, threshold, delivery):
    events = {(r["ticker"], r["side"], r["segment"], r["event"].onset) for r in rows if r["event"]}
    detected, last = set(), {}
    records = {m: [] for m in DELAYS}
    usable, observed_entries = Counter(), Counter()
    counts = Counter()
    lead = []
    for row, p in zip(rows, probabilities):
        ticker, side, decision = (row[k] for k in ("ticker", "side", "decision"))
        if p < threshold or decision < last.get((ticker, side), -1.) + COOLDOWN_S:
            continue
        last[ticker, side] = decision
        event = row["event"]
        if event is not None and not row["developing"]:
            identity = ticker, side, row["segment"], event.onset
            if identity in detected:
                counts["repeated_event_warning"] += 1
            else:
                counts["distinct_advance_warning"] += 1
                detected.add(identity)
                lead.append(event.onset - decision)
                for delay in DELAYS:
                    arrival = decision + delivery + delay
                    if arrival < event.onset:
                        usable[delay] += 1
                        quote = first_order_quote(row["rows"], row["times"], side, arrival,
                                                  arrival + ARRIVAL_WINDOW, entry=True)
                        observed_entries[delay] += bool(quote and quote[0] < event.onset and quote[1] <= row["ask"] + 1e-9)
        elif row["developing"]:
            counts["developing_or_post_onset"] += 1
        elif "rise" in row["labels"]:
            counts["false_alarm"] += 1
        else:
            counts["unverifiable"] += 1
        for delay in DELAYS:
            net, lower, status = hypothetical(row, delay, delivery)
            records[delay].append({"ticker": ticker, "entry": status, "net": net, "lower": lower,
                                   "hit": None, "time_hit": None})
    return {"eligible": len(rows), "warnings": dict(counts), "distinct_events_with_eligible_opportunities": len(events),
            "missed_events": len(events - detected), "advance_seconds_median": float(np.median(lead)) if lead else None,
            "usable_warnings_by_reaction": {d: usable[d] for d in DELAYS},
            "usable_with_observed_entry_by_reaction": {d: observed_entries[d] for d in DELAYS},
            "hypothetical_economics": {d: economics(records[d], len(rows)) for d in DELAYS}}


def evaluate(fit, assessment, delivery):
    if not fit or not assessment:
        return {"status": "NO_ELIGIBLE_OPPORTUNITIES"}
    if {r["ticker"] for r in fit} & {r["ticker"] for r in assessment}:
        raise ValueError("fit and assessment overlap")
    boundary = min(r["open"] for r in assessment)
    if any(r["open"] >= boundary for r in fit):
        raise ValueError("fit chronology reversed")
    train = [r for r in fit if r["open"] + 900 < boundary and "rise" in r["labels"]]
    y = [r["labels"]["rise"] for r in train]
    counts = {event: len({row["ticker"] for row, label in zip(train, y) if label == event}) for event in (0, 1)}
    if len({r["ticker"] for r in train}) < MIN_MARKETS or min(counts.values()) < 5:
        return {"status": "INSUFFICIENT_TRAINING_COVERAGE", "class_markets": counts}
    p = {}
    for model, features in (("quote_logistic", "quote_features"), ("onset_logistic", "enhanced")):
        p[model] = fit_predict([r[features] for r in train], y, [r[features] for r in assessment], True, 10.)
    p["developing_momentum"] = np.asarray([float(r["developing_baseline"]) for r in assessment])
    masks = {"all": np.ones(len(assessment), dtype=bool),
             "final_120": np.asarray([r["remaining"] <= 120 for r in assessment]),
             "final_60": np.asarray([r["remaining"] <= 60 for r in assessment])}
    for band in sorted({r["band"] for r in assessment}):
        masks[band] = np.asarray([r["band"] == band for r in assessment])
    result = {}
    for name, mask in masks.items():
        opportunities = [row for row, keep in zip(assessment, mask) if keep]
        forecasts = {model: values[mask] for model, values in p.items()}
        result[name] = {"forecasts": scores(opportunities, "rise", forecasts),
                        "events": {model: {cut: warning_report(opportunities, probability, cut, delivery) for cut in CUTS}
                                   for model, probability in forecasts.items()}}
    return {"status": "DEVELOPMENT_ONLY", "fit_class_markets": counts, "groups": result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path, required=True)
    parser.add_argument("--registry-sha256", required=True)
    for phase in ("fit", "calibration"):
        parser.add_argument(f"--{phase}", type=Path, required=True)
        parser.add_argument(f"--{phase}-sha256", required=True)
    a = parser.parse_args()
    try:
        plan = registry(a.registry, a.registry_sha256)
        guard_cohort(plan)
        if any(begin < NEW_RECORDING_START for begin, _ in plan.spans.values()):
            raise ValueError("new reversal cohorts must follow the conservative December 17 protection boundary")
        spec = pinned_json(a.registry, plan.digest)["road90_reversal_events"]
        delivery = spec["delivery_seconds"]
        if spec["protocol_sha256"] != protocol_sha256() or delivery not in (0, 2, 5):
            raise ValueError("reversal protocol or delivery assumption mismatch")
        if not max(plan.frozen, plan.spans["calibration"][1]) <= utc_now() < plan.spans["prospective"][0]:
            raise ValueError("only released development phases in the registered gap are allowed")
        preflight()
        fit, assess = (list(phase_quotes(getattr(a, phase), getattr(a, f"{phase}_sha256"), plan, phase))
                       for phase in ("fit", "calibration"))
        result = {h: evaluate([row for m in fit for row in candidate_rows(m, h)],
                              [row for m in assess for row in candidate_rows(m, h)], delivery) for h in HORIZONS}
        print(json.dumps({"mode": "development_only", "kind": "contract_bid_reversal",
                          "delivery_seconds_assumption": delivery, "horizons": result}, allow_nan=False))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
