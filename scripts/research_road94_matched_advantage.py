"""Matched official settlement comparisons, with costs on separate recorded quote tapes."""
from __future__ import annotations

import argparse
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from registry_fingerprints import closure
from research_engine_c_streamed import preflight
from research_master_coordination import guard_cohort
from research_road90 import phase_quotes
from research_road90_official_settlement import INDEX, OPERATORS, SCHEMA, STAGES, iso_epoch, tick, validate_tick
from research_road90_settlement_scenario import Rule, estimate
from src.signals_display.contract_rules import ContractRuleSnapshot, decimal_value, snapshot
from research_road90_phase2_master_runner import _json_bytes, _new_file, _num, _pinned
from research_road90_reversal_events import NEW_RECORDING_START
from research_road94_kalshi_intake import DIGEST, audit
from research_scalp import fee
from research_scalp_execution_audit import ARRIVAL_WINDOW, first_order_quote
from research_sledgehammer_cohort import registry, utc_now

PROBABILITY_MODELS = ("btc_only", "kalshi_only", "btc_kalshi", "master", "production")
MANUAL = (3, 5, 10, 15)
MIN_DAYS = 15
MIN_MARKETS = 100
ALPHA = .05


@dataclass(frozen=True)
class Observation:
    market: str
    opened: float
    stage: int
    actual_yes: bool
    estimates: dict
    fee_multiplier: float | None = None
    available: dict | None = None


def call(p):
    return None if p == .5 else p > .5


def day_interval(delta, opened, alpha):
    days = opened.astype("int64") // 86400
    unique = np.unique(days)
    if len(unique) < MIN_DAYS or len(delta) < MIN_MARKETS:
        return None
    effects = np.array([np.mean(delta[days == day]) for day in unique])
    draw = np.random.default_rng(90279).choice(effects, (7000, len(effects)), replace=True).mean(axis=1)
    low, high = np.quantile(draw, [alpha / 2, 1 - alpha / 2])
    return {"daily_mean": float(effects.mean()), "lower": float(low), "upper": float(high),
            "days": len(unique), "markets": len(delta), "scope": "paired_utc_day_bootstrap_diagnostic"}


def proper_score(rows, name, baseline, alpha):
    if not rows:
        return None
    y = np.array([r.actual_yes for r in rows], dtype=float)
    p = np.array([r.estimates[name] for r in rows])
    q = np.array([r.estimates[baseline] for r in rows])
    a = np.array([r.opened for r in rows])
    loss, control = (p - y)**2, (q - y)**2
    # A tie in either forecast is kept in the probability sample. Direction is assessed only on matched calls.
    both = (p != .5) & (q != .5)
    p_correct = (p > .5) == y
    q_correct = (q > .5) == y
    disagreement = both & ((p > .5) != (q > .5))
    def log_loss(v):
        v = np.clip(v, 1e-6, 1 - 1e-6)
        return float(np.mean(-y * np.log(v) - (1 - y) * np.log1p(-v)))
    return {
        "markets": len(rows), "direction_matched_calls": int(both.sum()), "candidate_ties": int((p == .5).sum()),
        "baseline_ties": int((q == .5).sum()),
        "candidate_correct": int((p_correct & both).sum()), "baseline_correct": int((q_correct & both).sum()),
        "disagreements": int(disagreement.sum()), "candidate_correct_on_disagreement": int((disagreement & p_correct).sum()),
        "candidate_brier": float(loss.mean()), "baseline_brier": float(control.mean()),
        "candidate_log_loss": log_loss(p), "baseline_log_loss": log_loss(q),
        "brier_difference": float(np.mean(loss - control)),
        "brier_difference_interval": day_interval(loss - control, a, alpha),
    }


def agreement(rows, name):
    matched = [row for row in rows if name in row.estimates and "quote_mid" in row.estimates
               and call(row.estimates[name]) is not None and call(row.estimates["quote_mid"]) is not None]
    wrong = sum((call(r.estimates[name]) == r.actual_yes) != (call(r.estimates["quote_mid"]) == r.actual_yes)
                for r in matched)
    return {"matched": len(matched), "disagreed": wrong,
            "candidate_correct": sum(call(r.estimates[name]) == r.actual_yes for r in matched),
            "kalshi_favored_correct": sum(call(r.estimates["quote_mid"]) == r.actual_yes for r in matched)}


def decision_net(row, p, delay, slippage):
    if row.available is None:
        return None
    side = call(p)
    if side is None:
        return 0.
    ask = row.available[delay].get("UP" if side else "DOWN")
    if ask is None:
        return None
    paid = ask + slippage
    if not 0 < paid < 1:
        return None
    return float(row.actual_yes == side) - paid - fee(paid, 1, row.fee_multiplier)


def cost_report(rows, name, base, slippage):
    out = {}
    for delay in MANUAL:
        pairs = [(r, decision_net(r, r.estimates[name], delay, slippage),
                  decision_net(r, r.estimates[base], delay, slippage))
                 for r in rows if r.available is not None]
        matched = [(c, b) for _, c, b in pairs if c is not None and b is not None]
        out[delay] = {
            "attempts_with_tape": len(pairs), "matched_priced_attempts": len(matched),
            "candidate_unpriced": sum(c is None for _, c, _ in pairs),
            "baseline_unpriced": sum(b is None for _, _, b in pairs),
            "candidate_net_dollars_per_matched_attempt": float(np.mean([c for c, _ in matched])) if matched else None,
            "baseline_net_dollars_per_matched_attempt": float(np.mean([b for _, b in matched])) if matched else None,
        }
    return out


def summarize(observations, names, slippage):
    stages = defaultdict(list)
    for row in observations:
        stages[row.stage].append(row)
    # All pairwise primary comparisons use the same complete roster in each stage.
    names = (*names, "independent_average_scenario")
    alpha = ALPHA / (len(STAGES) * (len(names) + 2))
    report = {}
    for stage, rows in sorted(stages.items()):
        common = [r for r in rows if all(n in r.estimates for n in ("quote_mid", "reference_sign", *names))]
        comparisons = {name: proper_score(common, name, "quote_mid", alpha) for name in names}
        if "btc_only" in names and "btc_kalshi" in names:
            comparisons["btc_kalshi_vs_btc_only"] = proper_score(common, "btc_kalshi", "btc_only", alpha)
        if "kalshi_only" in names and "btc_kalshi" in names:
            comparisons["btc_kalshi_vs_kalshi_only"] = proper_score(common, "btc_kalshi", "kalshi_only", alpha)
        report[stage] = {
            "recorded_markets": len(rows), "complete_probability_roster_markets": len(common),
            "complete_roster_coverage": len(common) / len(rows),
            "missing_by_model": {n: sum(n not in r.estimates for r in rows)
                                 for n in ("reference_sign", "quote_mid", *names)},
            "directional_redundancy_pairwise": {n: agreement(rows, n) for n in ("reference_sign", *names)},
            "probability_common_sample": comparisons,
            "settle_held_simulation": {n: cost_report(common, n, "quote_mid", slippage) for n in names},
        }
    return report


def recorded_settlement(raw, phase, now, offset, stage_offsets):
    """Verify the original decision clock, including locks offset from nominal minutes."""
    at = raw["decision_at"]
    market, series = raw["market_metadata"], raw["series_metadata"]
    received = raw["rule_received_at"]
    if (not _num(at) or iso_epoch(received) > at or market.get("series_ticker") != "KXBTC15M"
            or series.get("ticker") != "KXBTC15M"):
        raise ValueError("invalid rule clock or series")
    terms = snapshot(market, series, received_at=received)
    if (not isinstance(terms, ContractRuleSnapshot) or terms.rule_status != "STRUCTURED_SETTLEMENT_RULE_VERIFIED"
            or terms.rule_fingerprint != raw["rule_fingerprint"] or "cf benchmarks" not in terms.settlement_source.casefold()
            or terms.averaging_window_seconds != 60 or terms.observation_interval_seconds != 1):
        raise ValueError("unverified official averaging terms")
    opened, closed = iso_epoch(terms.opens_at), iso_epoch(terms.closes_at)
    if (not phase[0] <= opened <= at < closed <= phase[1] or closed - opened != 900
            or (at - opened) not in stage_offsets):
        raise ValueError("forecast has a different stage clock or falls outside its cohort")
    official = raw["official_outcome"]
    if (official.get("source") != "KALSHI_MARKET_FINAL" or official.get("ticker") != terms.ticker
            or official.get("rule_fingerprint") != terms.rule_fingerprint
            or not _num(official.get("received_at")) or not closed <= official["received_at"] <= now
            or official.get("result") not in ("yes", "no")):
        raise ValueError("unverified official outcome")
    strike = decimal_value(terms.strike, low=Decimal(".00000001"))
    final = decimal_value(official.get("expiration_value"), low=Decimal(".00000001"))
    if strike is None or final is None:
        raise ValueError("missing verified strike or expiration value")
    op = terms.comparison_operator
    compare = OPERATORS[op]
    yes = official["result"] == "yes"
    if compare(final, strike) != yes:
        raise ValueError("official expiration value and outcome disagree")

    estimates = {}
    quote = raw.get("quote")
    if quote is not None:
        bid, ask, observed, receipt = (quote.get(k) for k in ("yes_bid", "yes_ask", "observed", "receipt"))
        if (not all(_num(v) for v in (bid, ask, observed, receipt))
                or not 0 <= bid <= ask <= 1 or not at - 5 <= observed <= receipt <= at or quote.get("ticker") != terms.ticker):
            raise ValueError("quote clock, price or market identity invalid")
        estimates["quote_mid"] = (bid + ask) / 2
    if raw.get("reference") is not None:
        reference = tick(raw["reference"])
        validate_tick(reference, at)
        if at - reference.event_t <= 5:
            price_ref = decimal_value(reference.price)
            estimates["reference_sign"] = float(compare(price_ref, strike))
            history = [tick(v) for v in raw.get("volatility", ())]
            average = [tick(v) for v in raw.get("known_average", ())]
            for item in (*history, *average):
                validate_tick(item, at)
            if (len(history) == 31 and history[-1] == reference
                    and [x.event_t for x in history] == list(range(reference.event_t-30, reference.event_t+1))):
                above = op in (">", ">=")
                inclusive = (op == ">=") if above else (op == "<")
                rule = Rule(terms.ticker, INDEX, terms.rule_fingerprint, int(closed), float(strike),
                            "greater_or_equal" if inclusive else "greater", 60, 1, offset)
                volatility = float(np.sqrt(np.mean(np.diff([item.price for item in history])**2)))
                projected = estimate(rule, decision=at, reference=reference, average_ticks=average,
                                     sigma_per_sqrt_sec=volatility)["p_up"]
                if projected is not None:
                    estimates["independent_average_scenario"] = projected if above else 1 - projected
    return terms.ticker, int(closed - at), yes, estimates


def assess_row(raw, span, now, models, offset, quote, stage_offsets=tuple(900 - s for s in STAGES)):
    at = raw["decision_at"]
    for name, record in raw.get("model_predictions", {}).items():
        clocks = tuple(record.get(key) for key in ("input_cutoff", "emitted_at", "available_at"))
        if (name not in models or not all(_num(x) for x in clocks)
                or not clocks[0] <= clocks[1] <= clocks[2] <= at or clocks[0] < at - 5):
            raise ValueError("model inputs, publication or receipt violate the decision cutoff")
    market = raw["market_metadata"]
    opened = iso_epoch(market.get("open_time", market.get("opens_at")))
    ticker, stage, result, estimates = recorded_settlement(raw, span, now, offset, stage_offsets)
    for name, record in raw.get("model_predictions", {}).items():
        p = record.get("probability")
        if (record.get("ticker") != ticker or record.get("sha256") != models[name]
                or record.get("outcome") != "KXBTC15M_OFFICIAL_YES" or not _num(p) or not 0 <= p <= 1):
            raise ValueError("unmatched model identity, artifact, or settlement target")
        estimates[name] = p
    asks, multiplier = None, None
    if quote is not None:
        if iso_epoch(quote["opens_at"]) != opened or quote["ticker"] != ticker:
            raise ValueError("settlement packet and execution tape are not matched")
        rows = quote["rows"]
        ts = [row["t"] for row in rows]
        observed = raw.get("quote")
        if observed:
            # Identical decision quote and physical tape identity must be present for the simulation.
            index = bisect_left(ts, observed["observed"] - opened - 1e-5)
            if (index >= len(ts) or abs(opened + ts[index] - observed["observed"]) > 1e-5
                    or abs(opened + rows[index]["receipt_t"] - observed["receipt"]) > 1e-5
                    or abs(rows[index]["ub"] - observed["yes_bid"]) > 1e-9
                    or abs(rows[index]["ua"] - observed["yes_ask"]) > 1e-9):
                raise ValueError("market comparator quote does not match the executable tape")
            multiplier = quote["fee_multiplier"]
            asks = {}
            for delay in MANUAL:
                arrival = at - opened + delay
                asks[delay] = {}
                for side in ("UP", "DOWN"):
                    fill = first_order_quote(rows, ts, side, arrival, min(899.999999, arrival + ARRIVAL_WINDOW),
                                             entry=True) if arrival < 900 else None
                    if fill is not None:
                        asks[delay][side] = fill[1]
    return Observation(ticker, opened, stage, bool(result), estimates, multiplier, asks)


def protocol_sha256():
    return sha256(_json_bytes(closure((Path(__file__).stem,)))).hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("registry", "packet", "quotes", "evidence", "out"):
        p.add_argument("--" + name, type=Path, required=name in ("registry", "packet", "out"))
        if name != "out":
            p.add_argument("--" + name + "-sha256", required=name in ("registry", "packet"))
    args = p.parse_args()
    preflight()
    if args.out.exists():
        raise FileExistsError(args.out)
    plan = registry(args.registry, args.registry_sha256)
    guard_cohort(plan)
    span, now = plan.spans["prospective"], utc_now()
    if span[0] < NEW_RECORDING_START or now < span[1]:
        raise ValueError("requires a separately registered mature phase after December 17 boundary")
    spec = json.loads(_pinned(args.registry, plan.digest, 1_000_000))["road94_matched_advantage"]
    models = spec["comparators"]
    offset, slippage = spec["last_sample_offset_s"], spec["slippage_fraction_per_fill"]
    stage_offsets = spec["stage_offsets_s"]
    if (spec["protocol_sha256"] != protocol_sha256() or not isinstance(models, dict) or not models
            or any(n not in PROBABILITY_MODELS or not isinstance(h, str) or not DIGEST.fullmatch(h)
                   for n, h in models.items())
            or len(stage_offsets) != len(set(stage_offsets)) or not 1 <= len(stage_offsets) <= len(STAGES)
            or any(type(s) is not int or not 0 <= s < 900 for s in stage_offsets)
            or type(offset) is not int or offset not in (0, 1) or not _num(slippage) or not 0 <= slippage <= .05):
        raise ValueError("unregistered protocol, artifact, official sample offset or cost")
    manifest = json.loads(_pinned(args.packet / "manifest.json", args.packet_sha256, 128_000))
    if (manifest["schema"] != SCHEMA or manifest["registry_sha256"] != plan.digest
            or manifest["phase"] != "prospective" or manifest["index"] != INDEX
            or manifest["observation_clock"] != "actual_local_receipt"):
        raise ValueError("invalid matched settlement packet")
    tape = {}
    if any(v is not None for v in (args.quotes, args.quotes_sha256, args.evidence, args.evidence_sha256)):
        if not all(v is not None for v in (args.quotes, args.quotes_sha256, args.evidence, args.evidence_sha256)):
            raise ValueError("execution simulation requires both verified quote and evidence packets")
        args.phase = "prospective"
        audit(args, now)
        tape = {row["ticker"]: row for row in phase_quotes(args.quotes, args.quotes_sha256, plan, args.phase)}
    lines = _pinned(args.packet / "settlements.jsonl", manifest["rows_sha256"], 64_000_000).splitlines()
    if not 0 < len(lines) == manifest["rows"] <= 25_000:
        raise ValueError("invalid matched settlement row count")
    observed, seen, identities, opening_ids = [], set(), {}, {}
    for line in lines:
        raw = json.loads(line)
        ticker = raw["market_metadata"]["ticker"]
        row = assess_row(raw, span, now, models, offset, tape.get(ticker), stage_offsets)
        key = (row.market, row.stage)
        identity = row.opened, row.actual_yes, raw["rule_fingerprint"], raw["official_outcome"]["expiration_value"]
        if (key in seen or identities.setdefault(row.market, identity) != identity
                or opening_ids.setdefault(row.opened, row.market) != row.market):
            raise ValueError("duplicate row or conflicting official outcome")
        seen.add(key)
        observed.append(row)
    _new_file(args.out, _json_bytes({"scope": "official_settlement_only_not_contract_appreciation",
                                    "registry_sha256": plan.digest, "packet_sha256": args.packet_sha256,
                                    "quote_manifest_sha256": args.quotes_sha256,
                                    "results": summarize(observed, tuple(sorted(models)), slippage)}))


if __name__ == "__main__":
    main()
