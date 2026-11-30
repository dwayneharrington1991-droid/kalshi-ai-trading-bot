"""Offline evaluation of whether the side ahead at a fixed late checkpoint loses."""

import argparse
import hashlib
import json
import math
from bisect import bisect_right
from collections import Counter
from datetime import timedelta, timezone
from pathlib import Path

from opening_research_evidence import _ts, diagnostics, probability
from research_trade_windows import VENUES, _trade_records

SCHEMA = "last-two-minute-flip-v1"
REQUIRED_COHORTS = {"V1", "V2", "V3", "V4", "V5", "OF1", "OF2", "OF3", "FX1", "FX2",
                    "MK1", "CAND2", "IND1", "LOCK2", "XM1", "FLIP1", "FRONTIER1-P", "SCALP1", "SCALP2"}
DISTANCE_BINS = (.5, 1., 2., 3.)
VOLATILITY_BINS = (.00005, .00015)
CHECKPOINTS = (120, 90, 60, 30, 15)
BRTI = "CF_BENCHMARKS_BRTI"
STRIKES = {"greater", "greater_or_equal"}
MIN_FIT = 100
MIN_BUCKET = 30
SHRINKAGE = 5


def _timestamp(value, field):
    parsed = _ts(value)
    if parsed is None:
        raise ValueError(f"missing or invalid offset timestamp: {field}")
    return parsed


def _sha(path, expected):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"SHA-256 mismatch: {path.name}")
    return data


def _ticker(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("market ticker required")
    return value.strip().upper()


def _contract(row):
    ticker = _ticker(row["ticker"])
    opened = _timestamp(row["opens_at"], "opening")
    closed = _timestamp(row["closes_at"], "close")
    if opened.timestamp() % 900 or closed != opened + timedelta(minutes=15):
        raise ValueError("expected an aligned 15-minute contract")
    return ticker, opened, closed


def _spec(raw):
    spec = json.loads(raw)
    if spec["schema"] != SCHEMA:
        raise ValueError("incorrect flip study schema")
    registered, development, test, end = (
        _timestamp(spec[k], k) for k in ("registered_at", "develop_from", "test_from", "test_until"))
    if not (development < test < end and registered < test):
        raise ValueError("registration must precede test and development must precede assessment")
    if any(x.timestamp() % 900 for x in (development, test, end)):
        raise ValueError("research windows must align to contract openings")
    if not isinstance(spec["reference_source"], str) or not spec["reference_source"].strip():
        raise ValueError("one declared reference source is required")
    protected = spec["protected"]
    if not isinstance(protected, dict) or not REQUIRED_COHORTS <= protected.keys():
        raise ValueError("protected opportunities require all registered cohort inventories")
    ids, times = set(), set()
    for inventory in protected.values():
        if not isinstance(inventory, list) or not inventory:
            raise ValueError("each protected cohort requires its complete inventory")
        for row in inventory:
            ids.add(_ticker(row["ticker"]))
            opening = _timestamp(row["opens_at"], "protected opening")
            if opening.timestamp() % 900:
                raise ValueError("protected opening off the contract grid")
            times.add(opening)
    slippage = spec["slippage_usd"]
    if not probability(slippage):
        raise ValueError("spec requires a fixed hypothetical slippage amount")
    return spec["reference_source"], development, test, end, ids, times, slippage


def _positive(x):
    return type(x) in (int, float) and 0 < x < 1e12


def _side(price, threshold, strike):
    yes = price >= threshold if strike == "greater_or_equal" else price > threshold
    return "UP" if yes else "DOWN"


def _quote(row, at, trailing):
    quote = row.get("quote")
    if not isinstance(quote, dict) or quote.get("side") != trailing:
        return None
    received, persisted = (_ts(quote.get(k)) for k in ("received_at", "recorded_at"))
    if None in (received, persisted) or not at - timedelta(seconds=5) <= received <= persisted <= at:
        return None
    event = _ts(quote.get("event_at"))
    if quote.get("event_at") is not None and (event is None or not at - timedelta(seconds=5) <= event <= received):
        return None
    bid, ask = quote.get("bid"), quote.get("ask")
    if not (probability(bid) and probability(ask) and 0 < bid <= ask < 1):
        return None
    size, fee = quote.get("ask_size"), quote.get("taker_fee_usd")
    return ((bid + ask) / 2, ask, fee if _positive(size) and size >= 1 and probability(fee) else None,
            "exchange_event" if event is not None else "receipt_only")


def _flow_and_depth(row, at, trailing):
    """Both venues must prove the raw execution window and comparable book depth."""
    flow, books = row.get("trade_captures"), row.get("books")
    if not isinstance(flow, dict) or not isinstance(books, dict):
        return None
    start = at - timedelta(seconds=60)
    signs = []
    for venue, product in VENUES.items():
        capture, book = flow.get(venue, {}), books.get(venue, {})
        if (not isinstance(capture, dict) or not isinstance(book, dict)
                or capture.get("product") != product or book.get("product") != product):
            return None
        first, end, proof = (_ts(capture.get(k)) for k in
                             ("coverage_started_at", "coverage_through_at", "coverage_verified_at"))
        if (capture.get("continuous_coverage") is not True or None in (first, end, proof)
                or not first <= start < end == proof == at):
            return None
        event, receipt = (_ts(book.get(k)) for k in ("event_at", "received_at"))
        bid, ask = book.get("bid_btc"), book.get("ask_btc")
        if (None in (event, receipt) or not at - timedelta(seconds=2) <= event <= receipt <= at
                or book.get("quality") != "VERIFIED" or book.get("depth_levels") != 20
                or not (_positive(bid) and _positive(ask))):
            return None
        try:
            trades = _trade_records(capture["trades"], at, start)
        except (KeyError, ValueError, TypeError):
            return None
        net = sum(t.btc if t.aggressor == "buy" else -t.btc for t in trades)
        signs.extend((int(net > 0) - int(net < 0), int(bid > ask) - int(bid < ask)))
    direction = 1 if trailing == "UP" else -1
    return direction if all(v == 1 for v in signs) else -direction if all(v == -1 for v in signs) else 0


def _partial_average(row, close, at, seconds, price, threshold, sigma, side):
    """Project the unknown part of the settlement average from a complete causal prefix."""
    samples = row.get("brti_partial_samples")
    start = close - timedelta(seconds=60)
    if not isinstance(samples, list) or not 0 < seconds < 60 or len(samples) != 60 - seconds:
        return None
    reference_event = _ts(row["reference_event_at"])
    total = 0.
    for offset, sample in enumerate(samples, 1):
        if not isinstance(sample, dict):
            return None
        event, receipt = (_ts(sample.get(k)) for k in ("event_at", "received_at"))
        value = sample.get("price")
        if (event != start + timedelta(seconds=offset) or receipt is None
                or not event <= receipt <= at or not _positive(value)
                or (event == reference_event and value != price)):
            return None
        total += value
    # A zero-drift price walk contributes each innovation to every later sample.
    walk_variance = seconds * (seconds + 1) * (2 * seconds + 1) / 6
    z = (total + seconds * price - 60 * threshold) / max(price * sigma * math.sqrt(walk_variance), 1e-12)
    return .5 * math.erfc((z if side == "UP" else -z) / math.sqrt(2))


def _features(row, close, source, seconds, rule):
    if row.get("reference_source") != source or _ts(row.get("decision_at")) != close - timedelta(seconds=seconds):
        return None
    at = close - timedelta(seconds=seconds)
    clocks = [_ts(row.get(k)) for k in ("reference_event_at", "reference_received_at",
                                       "threshold_received_at", "volatility_window_started_at",
                                       "volatility_window_ended_at", "volatility_received_at",
                                       "recorded_at")]
    if None in clocks:
        return None
    event, receipt, threshold_receipt, vol_start, vol_end, vol_receipt, recorded = clocks
    if (not at <= recorded <= at + timedelta(seconds=1)
            or not at - timedelta(seconds=5) <= event <= receipt <= at or threshold_receipt > at):
        return None
    if not (vol_start < vol_end and at - timedelta(seconds=5) <= vol_end <= vol_receipt <= at):
        return None
    price, threshold, volatility = (row.get(k) for k in ("reference_price", "threshold", "sigma_per_sqrt_second"))
    if (not all(_positive(v) for v in (price, threshold, volatility))
            or threshold != rule["threshold"] or row.get("rule_fingerprint") != rule["rule_fingerprint"]):
        return None
    strike = rule["strike_type"]
    side = _side(price, threshold, strike)
    distance = abs(math.log(price) - math.log(threshold)) / max(volatility * math.sqrt(seconds), 1e-12)
    live_p = row.get("recorded_live_p_up")
    live_at = _ts(row.get("recorded_live_at"))
    if not probability(live_p) or live_at is None or not at - timedelta(seconds=5) <= live_at <= at:
        live_p = None
    trailing = "DOWN" if side == "UP" else "UP"
    return (side, bisect_right(DISTANCE_BINS, distance), live_p, distance,
            _quote(row, at, trailing), _flow_and_depth(row, at, trailing),
            bisect_right(VOLATILITY_BINS, volatility),
            _partial_average(row, close, at, seconds, price, threshold, volatility, side) if source == BRTI else None)


def _crossed(rule, close, seconds, side, observed):
    """No crossing label unless the original official path covers every second."""
    path = rule.get("brti_reference_path")
    if not isinstance(path, list):
        return None
    start = close - timedelta(seconds=seconds)
    by_second = {}
    for row in path:
        if not isinstance(row, dict):
            return None
        event, receipt = (_ts(row.get(key)) for key in ("event_at", "received_at"))
        price = row.get("price")
        if None in (event, receipt) or not event <= receipt <= observed or not _positive(price):
            return None
        if start < event <= close:
            if event.microsecond or event in by_second:
                return None
            by_second[event] = price
    if len(by_second) != seconds:
        return None
    return int(any(_side(price, rule["threshold"], rule["strike_type"]) != side for price in by_second.values()))


def _read_rows(data):
    for line in data.splitlines():
        if line.strip():
            yield json.loads(line)


def evaluate(capture, official, spec):
    source, develop, test, end, protected_ids, protected_times, slippage = _spec(spec)
    settlements, used_opens = {}, set()
    for row in _read_rows(official):
        ticker, opened, closed = _contract(row)
        if ticker in protected_ids or opened in protected_times:
            raise ValueError("official export overlaps a protected market")
        observed = _timestamp(row["observed_at"], "official settlement receipt")
        if (ticker in settlements or opened in used_opens or not develop <= opened < end
                or observed < closed or row["outcome"] not in ("UP", "DOWN")
                or row.get("strike_type") not in STRIKES or not _positive(row.get("threshold"))
                or row.get("settlement_source") != BRTI or row.get("averaging_window_seconds") != 60
                or not isinstance(row.get("rule_fingerprint"), str) or len(row["rule_fingerprint"]) != 64
                or any(c not in "0123456789abcdef" for c in row["rule_fingerprint"])):
            raise ValueError("invalid, duplicate or out-of-window official settlement")
        settlements[ticker] = (opened, closed, observed, row)
        used_opens.add(opened)
    inputs = {}
    for row in _read_rows(capture):
        ticker, opened, closed = _contract(row)
        if ticker in protected_ids or opened in protected_times:
            raise ValueError("capture overlaps a protected market")
        seconds = row["seconds_remaining"]
        if (type(seconds) is not int or seconds not in CHECKPOINTS or (ticker, seconds) in inputs
                or ticker not in settlements or settlements[ticker][:2] != (opened, closed)):
            raise ValueError("duplicate snapshot or unmatched contract")
        inputs[ticker, seconds] = _features(row, closed, source, seconds, settlements[ticker][3])
    checkpoints = {str(seconds): _checkpoint(settlements, inputs, test, source, seconds, slippage)
                   for seconds in CHECKPOINTS}
    grid_slots = int((end - test).total_seconds()) // 900
    official_assessment = sum(opened >= test for opened, *_ in settlements.values())
    status = "RESEARCH_ONLY" if any(r["status"] == "RESEARCH_ONLY" for r in checkpoints.values()) else "INSUFFICIENT_DATA"
    return {"schema": SCHEMA, "status": status, "reference_source": source,
            "reference_status": "OFFICIAL_REFERENCE" if source == BRTI else "PROXY_ONLY",
            "assessment_grid_slots": grid_slots,
            "assessment_slots_without_official_settlement": grid_slots - official_assessment,
            "checkpoints": checkpoints}


def _checkpoint(settlements, inputs, test, source, seconds, slippage):
    totals, flips = Counter(), Counter()
    flow_totals, flow_flips, flow_controls, flow_control_flips = (Counter() for _ in range(4))
    crossing_counts, crossings = Counter(), Counter()
    assessment, opportunities = [], 0
    for ticker, (opened, closed, observed, rule) in sorted(settlements.items(), key=lambda pair: pair[1][0]):
        if opened >= test:
            opportunities += 1
        snapshot = inputs.get((ticker, seconds))
        if snapshot is None:
            continue
        side, bucket, live, distance, quote, flow, regime, partial = snapshot
        actual = int(side != rule["outcome"])
        crossing = _crossed(rule, closed, seconds, side, observed) if source == BRTI else None
        if opened >= test:
            assessment.append((side, bucket, live, actual, distance, quote, crossing, flow, regime, partial))
        elif observed < test:
            totals[side, bucket] += 1
            flips[side, bucket] += actual
            if crossing is not None:
                crossing_counts[side, bucket] += 1
                crossings[side, bucket] += crossing
            if flow is not None:
                flow_totals[side, bucket, flow] += 1
                flow_flips[side, bucket, flow] += actual
                flow_controls[side, bucket] += 1
                flow_control_flips[side, bucket] += actual
    n_fit, fit_flips = sum(totals.values()), sum(flips.values())
    counts = Counter(f"{r[0]}:{r[1]}" for r in assessment)
    actual_counts = Counter(f"{r[0]}:{r[1]}" for r in assessment if r[3])
    result = {"status": "INSUFFICIENT_DATA", "fit": n_fit,
              "assessment_opportunities": opportunities, "assessment_with_fresh_evidence": len(assessment),
              "assessment_missing_evidence": opportunities - len(assessment),
              "observed_by_side_distance_bucket": {k: {"n": n, "flips": actual_counts[k]} for k, n in counts.items()},
              "observed_flips_with_fresh_evidence": sum(row[3] for row in assessment),
              "assessment_crossing_labels": sum(row[6] is not None for row in assessment),
              "assessment_flow_and_depth": sum(row[7] is not None for row in assessment)}
    if n_fit < MIN_FIT or not 0 < fit_flips < n_fit or not assessment:
        return result
    base = (fit_flips + 1) / (n_fit + 2)
    scored = []
    crossing_scored = []
    flow_scored = []
    partial_scored = []
    by_volatility = {name: [] for name in ("LOW", "MEDIUM", "HIGH")}
    for side, bucket, live, actual, distance, quote, crossing, flow, regime, partial in assessment:
        key = (side, bucket)
        if crossing is not None and crossing_counts[key] >= MIN_BUCKET:
            crossing_scored.append(((crossings[key] + 1) / (crossing_counts[key] + 2), crossing))
        if totals[key] < MIN_BUCKET:
            continue
        p = (flips[key] + SHRINKAGE * base) / (totals[key] + SHRINKAGE)
        live_flip = (1 - live if side == "UP" else live) if live is not None else None
        baseline = .5 * math.erfc(distance / math.sqrt(2))
        scored.append((p, live_flip, actual, baseline, quote))
        by_volatility[("LOW", "MEDIUM", "HIGH")[regime]].append((p, baseline, actual))
        if partial is not None:
            partial_scored.append((partial, baseline, actual))
        flow_key = (*key, flow)
        if flow is not None and flow_totals[flow_key] >= MIN_BUCKET:
            control = (flow_control_flips[key] + 1) / (flow_controls[key] + 2)
            model = (flow_flips[flow_key] + SHRINKAGE * control) / (flow_totals[flow_key] + SHRINKAGE)
            flow_scored.append((model, control, actual))
    result["assessment_missing_supported_bucket"] = len(assessment) - len(scored)
    if not scored:
        return result
    p, _, y, baseline, _ = zip(*scored)
    elevated = [(p, actual) for p, actual in zip(p, y) if p >= .10]
    caught = sum(a for _, a in elevated)
    result.update(status="RESEARCH_ONLY", matched_assessment=len(scored), coverage=len(scored) / opportunities,
                  distance_model=_metrics(p, y), base_rate=_metrics([base] * len(y), y),
                  volatility_distance_baseline=_metrics(baseline, y),
                  alert_diagnostics={"threshold": .10, "alerts": len(elevated), "actual_flips_caught": caught,
                                     "false_alerts": len(elevated) - caught,
                                     "precision": caught / len(elevated) if elevated else None,
                                     "recall": caught / sum(y) if sum(y) else None,
                                     "false_positive_rate": (len(elevated) - caught) / (len(y) - sum(y))
                                     if len(y) > sum(y) else None})
    if crossing_scored:
        pc, yc = zip(*crossing_scored)
        result["separate_strike_crossing"] = _metrics(pc, yc)
        result["separate_strike_crossing"]["observed_crossings"] = result["separate_strike_crossing"].pop("observed_flips")
    if flow_scored:
        pf, control, yf = zip(*flow_scored)
        result["flow_and_depth_ablation"] = {"model": _metrics(pf, yf), "distance_control": _metrics(control, yf)}
    if partial_scored:
        pp, baseline, yp = zip(*partial_scored)
        result["partial_settlement_average_baseline"] = {
            "official_prefix_model": _metrics(pp, yp), "volatility_distance_baseline": _metrics(baseline, yp)}
    result["matched_by_volatility"] = {}
    for regime, rows in by_volatility.items():
        if rows:
            pr, baseline, yr = zip(*rows)
            result["matched_by_volatility"][regime] = {
                "distance_model": _metrics(pr, yr), "volatility_distance_baseline": _metrics(baseline, yr)}
    for tier in ("exchange_event", "receipt_only"):
        matched_quote = [(p, y, quote) for p, _, y, _, quote in scored if quote is not None and quote[-1] == tier]
        if matched_quote:
            qp, qy, quotes = zip(*matched_quote)
            result[f"kalshi_mid_{tier}"] = {"matched": len(qy), "kalshi": _metrics([q[0] for q in quotes], qy),
                                           "distance_model": _metrics(qp, qy)}
            cheap = [(p, y, q) for p, y, q in matched_quote if .01 <= q[1] <= .20]
            costs = [(p, y, q[1] + q[2] + slippage) for p, y, q in cheap
                     if q[2] is not None and q[1] + slippage < 1]
            selected = [(y, cost) for p, y, cost in costs if p > cost]
            result[f"cheap_quote_research_{tier}"] = {"quoted": len(cheap), "cost_measurable": len(costs),
                                                     "observed_flips": sum(y for _, y, _ in cheap),
                                                     "hypothetical_entries": len(selected),
                                                     "mean_hypothetical_net": sum(y - cost for y, cost in selected)
                                                     / len(selected) if selected else None}
    matched = [(p, live, y) for p, live, y, _, _ in scored if live is not None]
    if matched:
        p, live, y = zip(*matched)
        result["recorded_live_on_identical_markets"] = {"baseline": _metrics(live, y), "distance_model": _metrics(p, y)}
    return result


def _metrics(p, y):
    n, count = len(y), sum(y)
    rate = count / n
    fine_edges = (0, .01, .025, .05, .10, .15, .20, .25, 1)
    fine = {}
    for value, outcome in zip(p, y, strict=True):
        index = min(len(fine_edges) - 2, bisect_right(fine_edges, value) - 1)
        totals = fine.setdefault(index, [0, 0., 0])
        totals[0] += 1
        totals[1] += value
        totals[2] += outcome
    calibration = diagnostics(p, y)
    for bucket in calibration["calibration"]:
        bucket["observed_event_rate"] = bucket.pop("up_rate")
    return {"n": n, "observed_flips": count, "observed_flip_rate": rate,
            "observed_flip_rate_wilson_ci95": _wilson(n, rate),
            "directional_accuracy": sum((s >= .5) == bool(outcome) for s, outcome in zip(p, y, strict=True)) / n,
            "brier": sum((a - b) ** 2 for a, b in zip(p, y, strict=True)) / n, **calibration,
            "low_probability_calibration": [
                {"range": [fine_edges[index], fine_edges[index + 1]], "n": size,
                 "mean_p": total / size, "rate": events / size, "wilson_ci95": _wilson(size, events / size)}
                for index, (size, total, events) in sorted(fine.items())]}


def _wilson(n, rate):
    denom = 1 + 1.96**2 / n
    center = (rate + 1.96**2 / (2 * n)) / denom
    radius = 1.96 * math.sqrt(rate * (1 - rate) / n + 1.96**2 / (4 * n**2)) / denom
    return [max(0, center - radius), min(1, center + radius)]


def display_payload(row, rule, now):
    """Read-only dashboard contract. Research estimates await prospective validation."""
    payload = {"schema": SCHEMA, "status": "INSUFFICIENT_DATA", "model_version": SCHEMA,
               "leading_side": None, "trailing_side": None, "trailing_ask": None, "quote_age_s": None,
               "p_trailing_wins": None, "p_strike_crossing": None, "uncertainty": "UNVALIDATED",
               "reference_age_s": None, "distance_from_strike_usd": None, "seconds_remaining": None,
               "last_updated": now.astimezone(timezone.utc).isoformat()}
    try:
        ticker, opening, close = _contract(row)
        if _contract(rule) != (ticker, opening, close) or rule.get("strike_type") not in STRIKES:
            return payload
        if rule.get("settlement_source") != BRTI or rule.get("averaging_window_seconds") != 60:
            return payload
        seconds = row["seconds_remaining"]
        at = _timestamp(row.get("decision_at"), "decision")
        remaining = (close - now).total_seconds()
        recorded = _timestamp(row.get("recorded_at"), "snapshot persistence")
        if (type(seconds) is not int or seconds not in CHECKPOINTS or recorded > now
                or not 0 <= (now - at).total_seconds() <= 5 or not 0 < remaining <= 120):
            return payload
        reference_age = (now - _timestamp(row.get("reference_event_at"), "reference")).total_seconds()
        if reference_age > 5:
            return payload
        features = _features(row, close, BRTI, seconds, rule)
    except (KeyError, TypeError, ValueError):
        return payload
    if features is not None:
        side, _, _, _, quote, *_ = features
        quote_age = None
        if quote:
            raw_quote = row["quote"]
            quote_age = (now - _ts(raw_quote.get("event_at") or raw_quote["received_at"])).total_seconds()
            if quote_age > 5:
                quote = None
        payload.update(status="RESEARCH_ONLY", ticker=ticker, leading_side=side,
                       trailing_side="DOWN" if side == "UP" else "UP", trailing_ask=quote[1] if quote else None,
                       quote_age_s=quote_age, reference_age_s=reference_age,
                       distance_from_strike_usd=row["reference_price"] - row["threshold"],
                       seconds_remaining=max(1, math.ceil(remaining)))
    return payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("capture", "official", "spec"):
        parser.add_argument("--" + name, type=Path, required=True)
        parser.add_argument("--" + name + "-sha256", required=True)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    result = evaluate(_sha(args.capture, args.capture_sha256), _sha(args.official, args.official_sha256),
                      _sha(args.spec, args.spec_sha256))
    result.update(capture_sha256=args.capture_sha256, official_sha256=args.official_sha256, spec_sha256=args.spec_sha256)
    with args.out.open("x", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, allow_nan=False)
        handle.write("\n")
    return 0 if result["status"] == "RESEARCH_ONLY" else 2


if __name__ == "__main__":
    raise SystemExit(main())
