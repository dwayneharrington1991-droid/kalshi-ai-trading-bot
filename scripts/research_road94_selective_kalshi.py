"""Freeze and independently assess selective Kalshi opportunities. Research only."""
from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import defaultdict
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from registry_fingerprints import closure
from research_engine_c_streamed import preflight
from research_road90 import phase_quotes
from research_road90_dynamic_flip import rows as decision_rows
from research_road90_phase2_master_runner import _json_bytes, _new_file, _num, _pinned
from research_road90_reversal_events import continuous_points, reversals
from research_road94_book_regimes import cusum
from research_road94_horizon_kalshi import high_upside, replay
from research_road94_kalshi_intake import audit
from research_road94_selective import (FAMILIES, MANUAL, PRIMARY, Row, apply_calibration, brier_diagnostics, calibrator, first_warnings,
                                       fit, fit_diagnostics, metrics,
                                       predict, qualified, score_diagnostics, threshold_curve)
from research_scalp_execution_audit import ARRIVAL_WINDOW, first_order_quote, price
from research_sledgehammer_cohort import registry, utc_now

HORIZONS = (30, 60, 120, 180, 300)
PROCESSING = 2
LEAD = 10
MIN_TARGET_ROWS = 100


def protocol_sha256():
    return sha256(_json_bytes(closure((Path(__file__).stem,)))).hexdigest()


def load_phase(config, plan, phase, now):
    packet = config["packets"][phase]
    params = argparse.Namespace(registry=Path(config["registry"]), registry_sha256=plan.digest, phase=phase,
                                quotes=Path(packet["quotes"]), quotes_sha256=packet["quotes_sha256"],
                                evidence=Path(packet["evidence"]), evidence_sha256=packet["evidence_sha256"])
    audit(params, now)
    return phase_quotes(params.quotes, params.quotes_sha256, plan, phase)


def cases(markets):
    output = defaultdict(list)
    for market in markets:
        tape = market["rows"]
        times = [r["t"] for r in tape]
        forecasts = {s: continuous_points(tape, s) for s in ("UP", "DOWN")}
        events = {s: [reversals(segment) for segment in segments] for s, segments in forecasts.items()}
        point_times = {s: [[p.observed for p in seg] for seg in segments] for s, segments in forecasts.items()}
        for h in HORIZONS:
            for sample in decision_rows(market, h):
                segment = forecasts[sample.side][sample.segment]
                bounds = point_times[sample.side][sample.segment]
                prior = segment[bisect_right(bounds, sample.t - 30) - 1:bisect_right(bounds, sample.t)]
                increments = np.diff([p.bid for p in prior])
                high, low = cusum(increments, max(.0005, float(np.median(np.abs(increments)))))
                seq = events[sample.side][sample.segment]
                developing = any(e.onset <= sample.t < e.confirmed + 15 for e in seq)
                onset = next((e.onset for e in seq if sample.t < e.onset and e.confirmed <= sample.t + h), None)
                output[h].append((replace(sample, features=(*sample.features, high, low), event=onset,
                                           developing=developing), tape, times))
    return output


def target_model(candidates):
    from sklearn.linear_model import Ridge

    known = [(r.features, r.peak - r.bid) for r, *_ in candidates if r.peak is not None]
    if len(known) < MIN_TARGET_ROWS:
        return None
    x, y = np.asarray([i[0] for i in known]), np.asarray([i[1] for i in known])
    model = Ridge(alpha=5.).fit(x, y)
    return {"coef": model.coef_.tolist(), "intercept": float(model.intercept_),
            "upper_residual": float(np.quantile(y - model.predict(x), .8))}


def target_for(sample, model):
    return float(np.clip(sample.bid + np.dot(sample.features, model["coef"]) + model["intercept"]
                         + model["upper_residual"], 0, 1))


def classify(sample, tape, times, target, delay, slippage):
    arrival = sample.t + PROCESSING + delay
    deadline = sample.t + sample.horizon
    entry = first_order_quote(tape, times, sample.side, arrival, min(arrival + ARRIVAL_WINDOW, deadline), entry=True)
    entry_label = None if entry is None else int(entry[1] + slippage <= sample.ask + 1e-9)
    result = replay(tape, times, sample.side, sample.t, sample.t + PROCESSING, sample.horizon,
                    sample.ask, target, sample.fee_multiplier, delay, slippage)
    lead = sample.event - arrival if sample.event is not None and not sample.developing else None
    timely = (int(lead >= LEAD) if lead is not None else
              0 if sample.developing or sample.future else None)
    raw_hit, adverse = None, None
    if entry_label == 1:
        paid = entry[1] + slippage
        path = [p for p in sample.future if p.observed > entry[0]]
        up = next((p.observed for p in path if p.bid >= target), None)
        stop = next((p.observed for p in path if p.bid <= paid - .05), None)
        raw_hit = int(up is not None and (stop is None or up < stop)) if sample.future else None
        adverse = int(stop is not None) if sample.future else None
    retained = int(result.status == "target") if result.net is not None and entry_label == 1 else None
    if retained:
        exit_at = sample.t + result.hit_seconds
        cutoff = bisect_right(times, entry[0])
        bids = [price(tape[i], sample.side, times[i]) for i in range(cutoff, bisect_right(times, exit_at))]
        retained = int(not any(bid is not None and bid <= paid - .05 for bid in bids))
    return Row(sample.market, sample.opened, sample.t, sample.side, sample.features, target,
               (entry_label, raw_hit, timely, retained), adverse, result.hit_seconds, result.net, lead)


def label(candidates, target, delay, slippage):
    prepared = []
    for row, tape, times in candidates:
        upper = target_for(row, target)
        if high_upside(row.ask, upper):
            prepared.append(classify(row, tape, times, upper, delay, slippage))
    return prepared


def score_saved(rows, models, alpha):
    output = {}
    for family, guard in models.items():
        probs = apply_calibration(predict(rows, family, guard["coefficients"]), guard["calibrator"])
        cut = guard["cut"]
        calls = first_warnings(rows, probs, cut) if cut is not None else []
        output[family] = {
            "calibration_frozen_cut": cut, "calibrator_applied": guard["calibrator"] is not None,
            "risk_and_timing": score_diagnostics(rows, family, guard["diagnostics"]),
            "matched_probability_error": brier_diagnostics(rows, probs),
            "qualified_selection": metrics(rows, calls, alpha),
            "diagnostic_fixed_cuts": threshold_curve(rows, probs, comparisons=len(HORIZONS) * len(FAMILIES) * len(MANUAL)),
        }
    return output


def freeze(fit_cases, cal_cases, slippage):
    output = {}
    for h in HORIZONS:
        cohort = fit_cases.get(h, [])
        markets = sorted({row.opened for row, *_ in cohort})
        if len(markets) < 12:
            output[h] = {"status": "insufficient_fit_markets", "fit_market_count": len(markets)}
            continue
        cutoff = markets[len(markets) // 2]
        target = target_model([c for c in cohort if c[0].opened < cutoff])
        if target is None:
            output[h] = {"status": "insufficient_peak_paths", "fit_market_count": len(markets)}
            continue
        fit_rows = label([c for c in cohort if c[0].opened >= cutoff], target, PRIMARY, slippage)
        cal_rows = label(cal_cases.get(h, []), target, PRIMARY, slippage)
        if not fit_rows or not cal_rows:
            output[h] = {"status": "no_high_upside_rows_in_phase", "fit_rows": len(fit_rows), "cal_rows": len(cal_rows)}
            continue
        cal_markets = sorted({row.opened for row in cal_rows})
        if len(cal_markets) < 2:
            output[h] = {"status": "insufficient_calibration_markets", "cal_market_count": len(cal_markets)}
            continue
        cal_cutoff = cal_markets[len(cal_markets) // 2]
        calibration_fit = [r for r in cal_rows if r.opened < cal_cutoff]
        selection = [r for r in cal_rows if r.opened >= cal_cutoff]
        models = {}
        for family in FAMILIES:
            spec = fit(fit_rows, family)
            if spec is not None:
                calibration = calibrator(calibration_fit, predict(calibration_fit, family, spec))
                probs = apply_calibration(predict(selection, family, spec), calibration)
                comparison_count = len(HORIZONS) * len(FAMILIES)
                curve = threshold_curve(selection, probs, comparisons=comparison_count)
                models[family] = {"coefficients": spec, "cut": qualified(curve) if calibration else None,
                                  "calibrator": calibration, "calibration_diagnostic": curve,
                                  "diagnostics": fit_diagnostics(fit_rows, family)}
        output[h] = {"peak_model": target, "models": models, "fit_rows": len(fit_rows), "cal_rows": len(cal_rows),
                     "unfitted_families": sorted(set(FAMILIES) - models.keys())}
    return output


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("freeze", "assess"))
    for field in ("config", "out", "freeze"):
        p.add_argument(f"--{field}", type=Path, required=field != "freeze")
    p.add_argument("--config-sha256", required=True)
    p.add_argument("--freeze-sha256")
    a = p.parse_args()
    preflight()
    if a.out.exists():
        raise FileExistsError(a.out)
    config = json.loads(_pinned(a.config, a.config_sha256, 128 * 1024))
    if config["schema"] != "road94-selective-packet/1":
        raise ValueError("unsupported selective packet descriptor")
    plan = registry(Path(config["registry"]), config["registry_sha256"])
    spec = json.loads(_pinned(Path(config["registry"]), plan.digest, 128 * 1024))["road94_selective"]
    slippage = spec["slippage_fraction_per_fill"]
    protocol = protocol_sha256()
    if not _num(slippage) or not 0 <= slippage <= .05 or spec["protocol_sha256"] != protocol:
        raise ValueError("invalid registered policy or protocol SHA-256")
    now = utc_now()
    boundary = plan.spans["prospective"][0]
    if a.mode == "freeze":
        if not plan.spans["calibration"][1] <= now < boundary:
            raise ValueError("freeze must follow calibration maturity and precede prospective opening")
        fitted = freeze(*(cases(load_phase(config, plan, s, now)) for s in ("fit", "calibration")), slippage)
        finished = utc_now()
        if finished >= boundary:
            raise ValueError("fitting finished after prospective opening")
        payload = {"schema": "road94-selective-freeze/1", "registry_sha256": plan.digest, "protocol_sha256": protocol,
                   "packets": {s: {k: v for k, v in config["packets"][s].items() if k.endswith("_sha256")}
                               for s in ("fit", "calibration")}, "frozen_at": finished, "models": fitted}
    else:
        frozen = json.loads(_pinned(a.freeze, a.freeze_sha256, 5_000_000))
        if (frozen["schema"] != "road94-selective-freeze/1" or frozen["registry_sha256"] != plan.digest
                or frozen["protocol_sha256"] != protocol or not plan.spans["calibration"][1] <= frozen["frozen_at"] < boundary):
            raise ValueError("freeze identity or clock mismatch")
        test = cases(load_phase(config, plan, "prospective", now))
        result = {}
        for h, value in frozen["models"].items():
            cohort = test.get(int(h), [])
            if "peak_model" not in value or not value["models"]:
                result[h] = {"status": value.get("status", "no_fitted_family")}
                continue
            for delay in MANUAL:
                rows = label(cohort, value["peak_model"], delay, slippage)
                alpha = .05 / (len(HORIZONS) * len(FAMILIES) * len(MANUAL))
                result[f"{h}/{delay}"] = {
                    "all_market_count": len({r[0].market for r in cohort}),
                    "high_upside_rows": len(rows), "families": score_saved(rows, value["models"], alpha) if rows else {},
                }
        payload = {"schema": "road94-selective-results/1", "registry_sha256": plan.digest,
                   "freeze_sha256": a.freeze_sha256, "results": result, "scope": "OFFLINE_RESEARCH_ONLY"}
    raw = _json_bytes(payload)
    _new_file(a.out, raw)
    print(sha256(raw).hexdigest())


if __name__ == "__main__":
    main()
