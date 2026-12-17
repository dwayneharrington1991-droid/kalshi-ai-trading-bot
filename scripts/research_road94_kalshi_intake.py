"""Validate a registered, receipt-clock Kalshi price-path research phase offline."""
from __future__ import annotations

import argparse
from collections import Counter
from decimal import Decimal
import json
from pathlib import Path
import re

from research_engine_c_streamed import preflight
from research_master_coordination import guard_cohort
from research_road90 import phase_quotes
from research_road90_official_settlement import OPERATORS, iso_epoch
from research_road90_phase2_master_runner import _num, _pinned
from research_road90_reversal_events import NEW_RECORDING_START
from research_road94_price_path import HORIZONS
from research_scalp import SIDES
from research_scalp_execution_audit import price
from research_sledgehammer_cohort import registry, utc_now
from src.signals_display.contract_rules import ContractRuleSnapshot, decimal_value, snapshot

DIGEST = re.compile(r"[0-9a-f]{64}\Z")
MAX_QUOTES = 400_000


def settlement(terms, official, close, now):
    if (official.get("source") != "KALSHI_MARKET_FINAL" or official.get("ticker") != terms.ticker
            or official.get("rule_fingerprint") != terms.rule_fingerprint
            or not _num(official.get("received_at")) or not close <= official["received_at"] <= now
            or official.get("result") not in ("yes", "no")):
        raise ValueError("unverified Kalshi result or receipt")
    final = decimal_value(official.get("expiration_value"), low=Decimal(".00000001"))
    strike = decimal_value(terms.strike, low=Decimal(".00000001"))
    if final is None or strike is None or OPERATORS[terms.comparison_operator](final, strike) != (official["result"] == "yes"):
        raise ValueError("official settlement contradicts the bound rule")


def validate_market(market, record, models, now):
    ticker = market["ticker"]
    opening, close = iso_epoch(market["opens_at"]), iso_epoch(market["closes_at"])
    metadata, series = record["market_metadata"], record["series_metadata"]
    rule_receipt = record["rule_received_at"]
    if (metadata.get("ticker") != ticker or metadata.get("series_ticker") != "KXBTC15M"
            or series.get("ticker") != "KXBTC15M"):
        raise ValueError("quote market and official metadata disagree")
    terms = snapshot(metadata, series, received_at=rule_receipt)
    if (not isinstance(terms, ContractRuleSnapshot) or terms.rule_status != "STRUCTURED_SETTLEMENT_RULE_VERIFIED"
            or terms.rule_fingerprint != record["rule_fingerprint"] or iso_epoch(terms.opens_at) != opening
            or iso_epoch(terms.closes_at) != close or "cf benchmarks" not in terms.settlement_source.casefold()
            or terms.averaging_window_seconds != 60 or terms.observation_interval_seconds != 1
            or terms.comparison_operator not in (">", ">=")
            or not iso_epoch(rule_receipt) <= opening):
        raise ValueError("unsupported market rule, side mapping, or metadata receipt")
    fees = record["fees"]
    if (fees.get("ticker") != ticker or not isinstance(fees.get("schedule_sha256"), str)
            or not DIGEST.fullmatch(fees["schedule_sha256"]) or not _num(fees.get("multiplier"))
            or fees["multiplier"] != market["fee_multiplier"]
            or not _num(fees.get("effective_from")) or not _num(fees.get("effective_until"))
            or not fees["effective_from"] <= opening < close <= fees["effective_until"]):
        raise ValueError("fee schedule identity or multiplier does not match the recording")
    settlement(terms, record["official_outcome"], close, now)

    previous_t = -1.
    coverage = Counter()
    for row in market["rows"]:
        t, event, receipt, age = (row.get(key) for key in ("t", "event_t", "receipt_t", "quote_age"))
        if (not all(_num(v) for v in (t, event, receipt, age)) or not 0 <= event <= receipt <= t < 900
                or t <= previous_t or abs(t - receipt - age) > .001):
            raise ValueError("missing, unordered, or inconsistent explicit quote clocks")
        previous_t = t
        coverage["snapshots"] += 1
        for side in SIDES:
            if price(row, side, t) is not None and price(row, side, t, entry=True) is not None:
                coverage[f"{side}_fresh_displayed"] += 1
    if not all(coverage[f"{side}_fresh_displayed"] for side in SIDES):
        raise ValueError("missing one or both verified side streams")

    predictions = set()
    for pred in record["predictions"]:
        at, lock, horizon, cutoff = (pred.get(key) for key in ("decision_at", "locked_at", "horizon", "input_cutoff"))
        if (not all(_num(v) for v in (at, lock, cutoff)) or type(horizon) is not int or horizon not in HORIZONS
                or not opening <= cutoff <= at <= lock <= at + 1 or at + horizon >= close
                or pred.get("ticker") != ticker or pred.get("side") not in SIDES
                or pred.get("target") != "FUTURE_EXECUTABLE_BID_PATH"
                or pred.get("model") not in models or pred.get("sha256") != models[pred["model"]]):
            raise ValueError("invalid locked prediction identity, clock or horizon")
        identity = pred["side"], at, horizon, pred["model"]
        if identity in predictions:
            raise ValueError("conflicting or duplicate locked prediction")
        predictions.add(identity)
    coverage["bound_predictions"] += len(predictions)
    return coverage


def audit(args, now):
    plan = registry(args.registry, args.registry_sha256)
    guard_cohort(plan)
    start, end = plan.spans[args.phase]
    if start < NEW_RECORDING_START or now < end or plan.frozen >= plan.spans["fit"][0]:
        raise ValueError("requires a matured and separately preregistered recording phase")
    bound = pinned_registry(args.registry, plan.digest)
    models = bound["models"]
    if not isinstance(models, dict) or not models or not all(isinstance(v, str) and DIGEST.fullmatch(v) for v in models.values()):
        raise ValueError("invalid frozen model versions")
    manifest = json.loads(_pinned(args.quotes / "manifest.json", args.quotes_sha256, 128 * 1024))
    sidecar = json.loads(_pinned(args.evidence, args.evidence_sha256, 32 * 1024 * 1024))
    if (manifest.get("quote_clock") != "actual_local_receipt"
            or not 0 < manifest["kalshi_quote_rows"] <= MAX_QUOTES
            or not 0 < manifest["files"]["kalshi.jsonl.gz"]["bytes"] <= 256 * 1024 * 1024
            or sidecar.get("schema") != "road94-kalshi-evidence/1"
            or sidecar.get("quote_manifest_sha256") != args.quotes_sha256
            or sidecar.get("registry_sha256") != plan.digest or sidecar.get("phase") != args.phase):
        raise ValueError("unbound quotes, evidence or receipt provenance")

    records = sidecar["markets"]
    seen = set()
    totals = Counter()
    for market in phase_quotes(args.quotes, args.quotes_sha256, plan, args.phase):
        ticker = market["ticker"]
        if ticker not in records:
            raise ValueError("market lacks its matching official evidence")
        totals.update(validate_market(market, records[ticker], models, now))
        if totals["snapshots"] > MAX_QUOTES:
            raise ValueError("bounded quote scan exceeded")
        seen.add(ticker)
    if not seen or seen != set(records):
        raise ValueError("evidence market identities do not match quote cohort")
    return {"phase": args.phase, "markets": len(seen), "coverage": dict(totals),
            "status": "PACKET_CHECKED_REPLAY_STILL_REQUIRED", "quote_manifest_sha256": args.quotes_sha256}


def pinned_registry(path, digest):
    return json.loads(_pinned(path, digest, 128 * 1024))["road94_price_path"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("fit", "calibration", "prospective"), required=True)
    for item in ("registry", "quotes", "evidence"):
        parser.add_argument(f"--{item}", type=Path, required=True)
        parser.add_argument(f"--{item}-sha256", required=True)
    args = parser.parse_args()
    try:
        preflight()
        print(json.dumps(audit(args, utc_now()), sort_keys=True))
    except (AttributeError, KeyError, OSError, TypeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
