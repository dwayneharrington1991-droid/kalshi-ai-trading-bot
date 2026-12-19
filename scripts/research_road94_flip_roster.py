"""Offline matched FLIP ledger replay for frozen Engines A–K and MASTER."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from registry_fingerprints import closure
from research_engine_c_streamed import preflight
from research_road90_phase2_master_runner import _json_bytes, _new_file, _num, _pinned
from research_road94_flip_appreciation import TARGET as APPRECIATION, classify_appreciation, economic_target
from research_road94_flip_specialist import LEADS, MANUAL, band
from research_road94_kalshi_intake import DIGEST
from research_road94_selective import brier_diagnostics, first_warnings, metrics
from research_road94_selective_kalshi import HORIZONS, cases, classify, load_phase
from research_sledgehammer_cohort import registry, utc_now
from scalp_alert_preview import contract_percent

SCHEMA = "road94-flip-roster/1"
TARGET = "KXBTC15M_EXECUTABLE_PRE_ONSET_FLIP"
ROSTER = (*tuple("ABCDEFGHIJK"), "MASTER")
MODEL_CUTOFF = .94
ENTRY_REACTION = 5
CERTIFIED_LEAD = 10
SPECIALISTS = ("quote_momentum", "two_book_spike", "queue_specialist", "low_price_late")


def protocol_sha256():
    return sha256(_json_bytes(closure((Path(__file__).stem,)))).hexdigest()


def parse_ledger(root, digest, plan, model_ids, horizon, target_digest, target_type):
    manifest = json.loads(_pinned(root / "manifest.json", digest, 128_000))
    if (manifest.get("schema") != SCHEMA or manifest.get("registry_sha256") != plan.digest
            or manifest.get("phase") != "prospective" or manifest.get("target") != target_type
            or manifest.get("horizon_s") != horizon or manifest.get("target_freeze_sha256") != target_digest
            or manifest.get("reaction_s") != ENTRY_REACTION or manifest.get("usable_lead_s") != CERTIFIED_LEAD):
        raise ValueError("forecast ledger is not bound to the exact frame contract")
    raw = _pinned(root / "predictions.jsonl", manifest["rows_sha256"], 32_000_000).splitlines()
    if not 0 < len(raw) == manifest["rows"] <= 50_000:
        raise ValueError("invalid ledger row count")
    forecasts = {}
    phase = plan.spans["prospective"]
    for line in raw:
        row = json.loads(line)
        engine, ticker, side, probability = (row.get(k) for k in ("engine", "ticker", "side", "probability"))
        cutoff, emitted, available, at = (row.get(k) for k in ("input_cutoff", "emitted_at", "available_at", "decision_at"))
        if (engine not in model_ids or row.get("model_sha256") != model_ids[engine]
                or not isinstance(ticker, str) or not ticker or side not in ("UP", "DOWN")
                or not all(_num(n) for n in (cutoff, emitted, available, at))
                or not phase[0] <= at < phase[1] or not at - 5 <= cutoff <= emitted <= available <= at
                or (probability is not None and (not _num(probability) or not 0 <= probability <= 1))
                or not _num(row.get("target_price")) or not 0 < row["target_price"] < 1):
            raise ValueError("forecast identity, probability, target or receipt is invalid")
        key = ticker, side, at, engine
        if key in forecasts:
            raise ValueError("duplicate engine forecast key")
        forecasts[key] = (probability, row["target_price"])
    return forecasts


def with_lead(row, minimum):
    entry, target, timely, retained = row.labels
    if row.lead is not None:
        timely = int(row.lead >= minimum)
    return replace(row, labels=(entry, target, timely, retained))


def compare(rows, present, engine, alpha):
    matched = [(row, p) for row, p in zip(rows, present, strict=True) if p is not None]
    warnings = first_warnings([r for r, _ in matched], [p for _, p in matched], MODEL_CUTOFF)
    return {"engine": engine, "probability_rows": len(matched),
            "probability_markets": len({r.market for r, _ in matched}),
            "unavailable_or_abstained_rows": len(rows) - len(matched),
            "warnings": metrics(rows, warnings, alpha)}


def primary_strata(rows, scores):
    matched = [(r, p) for r, p in zip(rows, scores, strict=True) if p is not None]
    calls = first_warnings([r for r, _ in matched], [p for _, p in matched], MODEL_CUTOFF)
    phase = lambda row: "final_60" if 900 - row.t <= 60 else "final_120_to_61" if 900 - row.t <= 120 else "earlier"
    filters = {"price_bands": lambda row: band(row.features[1]), "market_stages": phase,
               "sides": lambda row: row.side}
    return {group: {key: metrics([r for r in rows if classify(r) == key],
                                 [r for r in calls if classify(r) == key])
                    for key in sorted({classify(r) for r in rows})}
            for group, classify in filters.items()}


def evaluate(candidates, ledger, horizon, target_spec, slippage, target_type, lanes=ROSTER):
    from research_road94_horizon_kalshi import high_upside
    from research_road94_selective_kalshi import target_for

    requested = candidates.get(horizon, ())
    admitted = []
    remaining = set(ledger)
    for sample, tape, times in requested:
        identity = sample.market, sample.side, sample.opened + sample.t
        target = target_for(sample, target_spec)
        probabilities = {}
        for name in lanes:
            key = (*identity, name)
            if key in ledger:
                remaining.remove(key)
                p, supplied_target = ledger[key]
                if abs(target - supplied_target) > 1e-8:
                    raise ValueError("engine probability refers to a different dynamic price target")
                probabilities[name] = p
        qualifies = (economic_target(sample.ask, target, sample.fee_multiplier, slippage)
                     if target_type == APPRECIATION else high_upside(sample.ask, target))
        if qualifies:
            admitted.append((sample, tape, times, target, probabilities))
    if remaining:
        raise ValueError("forecast does not match an admitted quote decision")
    scanned_prices = dict(Counter(band(row[0].ask) for row in requested))
    if not admitted:
        return {"status": "NO_ADMITTED_DECISIONS", "scanned_rows": len(requested),
                "all_observed_price_bands_percent": scanned_prices}
    alpha = .05 / (len(lanes) * len(LEADS) * len(MANUAL))
    result = {}
    for d in MANUAL:
        score = classify_appreciation if target_type == APPRECIATION else classify
        outcomes = [score(sample, tape, times, target, d, slippage) for sample, tape, times, target, _ in admitted]
        by_lead = {}
        for lead in LEADS:
            observations = [with_lead(r, lead) for r in outcomes]
            by_lead[lead] = {name: compare(observations, [r[-1].get(name) for r in admitted], name, alpha)
                             for name in lanes}
        # Probabilities have a single registered target. Other timing assumptions are stress scenarios.
        base = [with_lead(r, CERTIFIED_LEAD) for r in outcomes]
        present = [name for name in lanes if any(r[-1].get(name) is not None for r in admitted)]
        complete = [i for i, row in enumerate(admitted) if all(row[-1].get(name) is not None for name in present)]
        common = {}
        stratified = {name: primary_strata(base, [r[-1].get(name) for r in admitted]) for name in present} \
                     if d == ENTRY_REACTION else {}
        if present and complete and d == ENTRY_REACTION:
            matched = [base[i] for i in complete]
            common = {name: brier_diagnostics(matched, np.array([admitted[i][-1][name] for i in complete]))
                      for name in present}
        result[d] = {"leads": by_lead, "primary_matched_brier": common, "primary_strata": stratified}
    return {"scanned_rows": len(requested), "admitted_rows": len(admitted),
            "all_observed_price_bands_percent": scanned_prices,
            "candidate_markets": len({item[0].market for item in admitted}),
            "price_bands_percent": {
                label: sum(band(item[0].ask) == label for item in admitted)
                for label in sorted({band(item[0].ask) for item in admitted})}, "delay_scenarios": result}


def preview(side, entry, target, onset_seconds, time_to_target):
    """Three-line research preview. Missing or inconsistent estimates produce no text."""
    if (side not in ("UP", "DOWN") or not all(_num(v) for v in (entry, target, onset_seconds, time_to_target))
            or not 0 < entry < target < 1 or not 0 < onset_seconds <= time_to_target):
        return None
    return (f"RESEARCH ONLY · FLIP WARNING — {side}\n"
            f"{contract_percent(entry)} | Dynamic target {contract_percent(target)}\n"
            f"Estimated onset {onset_seconds:g}s | Time to target {time_to_target:g}s")


def frozen_model_ids(spec, plan, target_digest, path, digest):
    if path is None and digest is None:
        if "planned_models" in spec:
            raise ValueError("planned lanes require a separately pinned model roster")
        return spec["models"], ROSTER
    if path is None or digest is None or "models" in spec:
        raise ValueError("provide the detached roster and its independent digest")
    lanes = (*ROSTER, *SPECIALISTS)
    planned = spec["planned_models"]
    frozen = json.loads(_pinned(path, digest, 128_000))
    at = frozen.get("frozen_at")
    if (not isinstance(planned, list) or len(planned) != len(set(planned)) or not set(planned) <= set(lanes)
            or frozen.get("schema") != "road94-flip-model-roster/1" or frozen.get("registry_sha256") != plan.digest
            or frozen.get("target_freeze_sha256") != target_digest or not _num(at)
            or not plan.spans["calibration"][1] <= at < plan.spans["prospective"][0]
            or set(frozen["models"]) != set(planned)):
        raise ValueError("detached model roster must freeze every planned lane before prospective opening")
    return frozen["models"], lanes


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("config", "freeze", "ledger", "out"):
        p.add_argument("--" + name, required=True, type=Path)
        if name != "out":
            p.add_argument("--" + name + "-sha256", required=True)
    p.add_argument("--model-roster", type=Path)
    p.add_argument("--model-roster-sha256")
    a = p.parse_args()
    preflight()
    if a.out.exists():
        raise FileExistsError(a.out)
    config = json.loads(_pinned(a.config, a.config_sha256, 128_000))
    if config.get("schema") != "road94-selective-packet/1":
        raise ValueError("must reference the verified PR #46 packet descriptor")
    path = Path(config["registry"])
    plan = registry(path, config["registry_sha256"])
    spec = json.loads(_pinned(path, plan.digest, 128_000))["road94_flip_roster"]
    horizon, target_type = spec["horizon_s"], spec["target"]
    ids, lanes = frozen_model_ids(spec, plan, a.freeze_sha256, a.model_roster, a.model_roster_sha256)
    now = utc_now()
    if (spec["protocol_sha256"] != protocol_sha256() or horizon not in HORIZONS or target_type not in (TARGET, APPRECIATION)
            or not ids or any(k not in lanes or not isinstance(v, str) or not DIGEST.fullmatch(v) for k, v in ids.items())
            or now < plan.spans["prospective"][1]):
        raise ValueError("invalid registered FLIP roster or prospective maturity")
    frozen = json.loads(_pinned(a.freeze, a.freeze_sha256, 5_000_000))
    slippage = spec["slippage_fraction_per_fill"]
    if (frozen.get("schema") != "road94-selective-freeze/1" or frozen.get("registry_sha256") != plan.digest
            or frozen.get("protocol_sha256") != spec["target_protocol_sha256"]
            or not plan.spans["calibration"][1] <= frozen["frozen_at"] < plan.spans["prospective"][0]
            or not _num(slippage) or not 0 <= slippage <= .05):
        raise ValueError("wrong target freeze or preregistered slippage")
    candidate_source = cases(load_phase(config, plan, "prospective", now))
    ledger = parse_ledger(a.ledger, a.ledger_sha256, plan, ids, horizon, a.freeze_sha256, target_type)
    target = frozen["models"][str(horizon)]["peak_model"]
    report = evaluate(candidate_source, ledger, horizon, target, slippage, target_type, lanes)
    blob = _json_bytes({"scope": "OFFLINE_FLIP_RESEARCH_ONLY_NO_DELIVERY",
                       "registry_sha256": plan.digest, "freeze_sha256": a.freeze_sha256,
                       "ledger_sha256": a.ledger_sha256, "model_roster_sha256": a.model_roster_sha256,
                       "unregistered_engines": sorted(set(lanes) - ids.keys()),
                       "target": target_type, "results": report})
    _new_file(a.out, blob)
    print(sha256(blob).hexdigest())


if __name__ == "__main__":
    main()
