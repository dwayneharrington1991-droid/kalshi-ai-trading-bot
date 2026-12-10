"""Generate distinct MASTER shadow labels from causal, size-qualified quote replays."""
import argparse
from bisect import bisect_right
from collections import Counter
import hashlib
import json
from pathlib import Path

from research_lower_price_scalps import DELAYS, opportunities
from research_scalp import exit_net, fee
from research_scalp_adaptive_targets import fixed_bid
from research_scalp_execution_audit import ARRIVAL_WINDOW, MAX_AGE, execute_exit, first_order_quote, price
from research_sledgehammer_cohort import market_stream, pinned_json, protocol_digest, registry, utc_now

HORIZON = 120
OBJECTIVE_CENTS = 3
STOP_NET = -.10
HEADS = ("future_bid_120", "adverse_excursion_120", "target_hit_120", "expected_net_120",
         "conditional_time_to_target_120", "deterioration_120")


def protocol_sha256():
    return protocol_digest(Path(__file__).name, "research_lower_price_scalps.py", "research_scalp_execution_audit.py",
                           "research_scalp_adaptive_targets.py", "research_sledgehammer_cohort.py", "research_scalp.py")


def label_set(context, rows, times, multiplier, entry, delay):
    """Return labels and an execution diagnostic. Missing evidence stays null."""
    decision, opened, side, limit = (context[k] for k in ("decision", "opened", "side", "ask"))
    target_at = decision + HORIZON
    end = target_at + delay + ARRIVAL_WINDOW
    labels = {}
    if not .20 <= limit <= .65 or end >= 900:
        return labels, "ineligible"
    if entry is None:
        return labels, "entry_unobserved"
    filled, paid = entry
    if paid > limit + 1e-9:
        return labels, "entry_limit_missed"
    target = fixed_bid(paid, multiplier, OBJECTIVE_CENTS)
    if target is None:
        return labels, "target_unavailable"

    def put(head, kind, value):
        labels[head] = {"kind": kind, "value": value, "target_at": opened + target_at, "known_at": opened + end}

    horizon_bid = first_order_quote(rows, times, side, target_at + delay, end)
    if horizon_bid is not None:
        put("future_bid_120", "verified_executable_bid", horizon_bid[1])
    path = []
    previous = filled
    continuous = True
    for i in range(bisect_right(times, filled), bisect_right(times, target_at)):
        t = times[i]
        bid = price(rows[i], side, t)
        if bid is None:
            continue
        receipt = t - rows[i]["quote_age"]
        if receipt <= previous:
            continue
        continuous &= receipt - previous <= MAX_AGE
        previous = receipt
        path.append(exit_net(bid, paid, multiplier))
    continuous &= target_at - previous <= MAX_AGE
    if path and (min(path) <= STOP_NET or continuous):
        put("adverse_excursion_120", "verified_executable_path", int(min(path) <= STOP_NET))
    if not continuous:
        return labels, "path_unobserved"
    outcome = execute_exit(rows, times, side, filled, paid, target, target_at, multiplier, delay, "target_with_stop")
    if outcome["net"] is not None:
        hit = (outcome["reason"] == "TARGET" and outcome["target_executed"]
               and outcome["exit_at"] <= target_at)
        put("target_hit_120", "verified_executable_path", int(hit))
        put("expected_net_120", "verified_executable_net", outcome["net"])
        if hit:
            put("conditional_time_to_target_120", "verified_executable_time_to_target", outcome["exit_at"] - decision)
    deterioration = execute_exit(rows, times, side, filled, paid, target, target_at, multiplier, delay,
                                 "target_with_deterioration")
    if deterioration["net"] is not None:
        put("deterioration_120", "verified_executable_path", int(deterioration["reason"] == "DETERIORATION"))
    return labels, "filled_exit_unobserved" if outcome["net"] is None else "observed"


def export(tape, delay):
    counts = Counter()
    examples = []
    for market in tape:
        for context, rows, times, multiplier, entry in opportunities(market, delay):
            labels, status = label_set(context, rows, times, multiplier, entry, delay)
            counts[status] += 1
            examples.append({"ticker": context["ticker"], "opens_at": context["opened"],
                             "decision_at": context["opened"] + context["decision"], "side": context["side"],
                             "qty": 1, "fee_multiplier": multiplier, "entry_limit": context["ask"],
                             "entry_cost": entry[1] + fee(entry[1], 1, multiplier) if status in {"filled_exit_unobserved", "path_unobserved", "observed"}
                             else None, "status": status, "labels": labels})
    return examples, dict(counts)


def join(features, labels, plan, phase, head, delay):
    common = {"registry_sha256": plan.digest, "phase": phase}
    if (features.get("schema") != "master-v1-features.v1" or labels.get("schema") != "master-executable-labels.v1"
            or any(packet.get(key) != val for packet in (features, labels) for key, val in common.items())
            or labels.get("delay") != delay):
        raise ValueError("feature and executable label provenance mismatch")

    def identity(row):
        return tuple(row[k] for k in ("ticker", "opens_at", "decision_at", "side"))

    indexed = {}
    for row in labels["rows"]:
        key = identity(row)
        if key in indexed:
            raise ValueError("duplicate executable label key")
        indexed[key] = row
    rows, seen = [], set()
    for row in features["rows"]:
        key = identity(row)
        if key in seen or "label" in row:
            raise ValueError("duplicate or already labelled feature snapshot")
        seen.add(key)
        record = indexed.get(key)
        if record is not None and row["ask"] != record["entry_limit"]:
            raise ValueError("decision ask does not match the replay")
        rows.append({**row, "label": record["labels"].get(head) if record is not None else None})
    return {"schema": "master-v1-export.v1", **common, "head": head, "rows": rows,
            "quote_clock": features.get("quote_clock")}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--registry", type=Path, required=True)
    ap.add_argument("--registry-sha256", required=True)
    ap.add_argument("--quotes", type=Path, required=True)
    ap.add_argument("--quotes-sha256", required=True)
    ap.add_argument("--phase", choices=("fit", "calibration", "prospective"), required=True)
    ap.add_argument("--delay", choices=DELAYS, type=int, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--features", type=Path)
    ap.add_argument("--features-sha256")
    ap.add_argument("--head", choices=HEADS)
    args = ap.parse_args()
    try:
        plan = registry(args.registry, args.registry_sha256)
        specification = pinned_json(args.registry, plan.digest)
        if specification.get("master_executable_label_protocol_sha256") != protocol_sha256() or (
            specification.get("master_v1", {}).get("executable_delay_seconds") != args.delay
        ):
            raise ValueError("executable label protocol differs from registration")
        lo, hi = plan.spans[args.phase]
        now = utc_now()
        if now < hi or (args.phase != "prospective" and now >= plan.spans["prospective"][0]):
            raise ValueError("phase is immature or outside development export period")
        examples, counts = export(market_stream(args.quotes, args.quotes_sha256, (lo, hi)), args.delay)
        payload = {"schema": "master-executable-labels.v1", "registry_sha256": plan.digest,
                   "quotes_sha256": args.quotes_sha256, "phase": args.phase, "delay": args.delay,
                   "target_net_cents": OBJECTIVE_CENTS, "stop_net": STOP_NET, "counts": counts, "rows": examples}
        if any((args.features, args.features_sha256, args.head)):
            if not all((args.features, args.features_sha256, args.head)):
                raise ValueError("feature packet, its digest and selected head are all required")
            feature_packet = pinned_json(args.features, args.features_sha256)
            payload = join(feature_packet, payload, plan, args.phase, args.head, args.delay)
            payload.update(quote_manifest_sha256=args.quotes_sha256, feature_sha256=args.features_sha256,
                           label_protocol_sha256=protocol_sha256(), label_status_counts=counts)
        raw = (json.dumps(payload, sort_keys=True, allow_nan=False) + "\n").encode()
        with args.out.open("xb") as stream:
            stream.write(raw)
        print(json.dumps({"sha256": hashlib.sha256(raw).hexdigest(), "counts": counts}))
    except (KeyError, OSError, TypeError, ValueError) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
