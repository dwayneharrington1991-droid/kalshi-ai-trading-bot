"""Freeze causal FLIP specialists for the existing PR #48 ledger evaluator."""
from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from registry_fingerprints import closure
from research_engine_c_streamed import preflight
from research_road90_phase2_master_runner import _json_bytes, _new_file, _num, _pinned
from research_road90_reversal_events import continuous_points
from research_road94_flip_appreciation import TARGET, classify_appreciation, economic_target
from research_road94_flip_roster import ENTRY_REACTION
from research_road94_selective_kalshi import cases, load_phase, target_for, protocol_sha256 as target_protocol
from research_sledgehammer_cohort import registry, utc_now

SCHEMA = "road94-flip-intelligence/1"
FAMILIES = {"quote_momentum": 7, "two_book_spike": 12, "queue_specialist": 16, "low_price_late": 16}
MIN_CLASS_MARKETS = 5
MAX_ROWS = 150_000


def protocol_sha256():
    return sha256(_json_bytes(closure((Path(__file__).stem,)))).hexdigest()


def causal_features(sample, tape, times, target):
    """Both sides use one bounded trailing slice. Return None if it has a gap."""
    stop = bisect_right(times, sample.t)
    start = bisect_right(times, sample.t - 20)
    trailing = tape[start:stop]
    pair = []
    for side in (sample.side, "DOWN" if sample.side == "UP" else "UP"):
        segments = continuous_points(trailing, side)
        if not segments:
            return None
        points = segments[-1]
        latest = points[-1]
        previous = [p for p in points if p.observed <= sample.t - 5]
        if not previous or latest.received > sample.t or sample.t - latest.received > 5:
            return None
        pair.append((points, latest, previous[-1]))
    own, now, old = pair[0]
    _, opposite, before = pair[1]
    if (now.ask, now.bid) != (sample.ask, sample.bid):
        return None
    our_move, their_move = now.ask - old.ask, opposite.ask - before.ask
    imbalance = (now.depth - now.ask_depth) / (now.depth + now.ask_depth)
    bid_add = bid_remove = ask_add = ask_remove = 0.
    for a, b in zip(own, own[1:]):
        if a.bid == b.bid:
            delta = np.log1p(b.depth) - np.log1p(a.depth)
            bid_add += max(0., delta)
            bid_remove += max(0., -delta)
        if a.ask == b.ask:
            delta = np.log1p(b.ask_depth) - np.log1p(a.ask_depth)
            ask_add += max(0., delta)
            ask_remove += max(0., -delta)
    return (sample.ask, sample.ask - sample.bid, (900-sample.t)/900, target-sample.ask,
            now.bid-old.bid, now.bid-own[0].bid, opposite.bid-before.bid,
            our_move, their_move, opposite.ask-opposite.bid, opposite.ask,
            float(their_move >= .01-1e-9 and our_move < .005-1e-9),
            imbalance, bid_add-bid_remove, ask_add-ask_remove, bid_add-ask_add)


def observations(entries, peak, slippage):
    result = []
    for sample, tape, times in entries:
        target = target_for(sample, peak)
        if not economic_target(sample.ask, target, sample.fee_multiplier, slippage):
            continue
        vector = causal_features(sample, tape, times, target)
        if vector is None:
            continue
        row = classify_appreciation(sample, tape, times, target, ENTRY_REACTION, slippage)
        result.append((row, vector))
        if len(result) > MAX_ROWS:
            raise ValueError("specialist phase row limit exceeded")
    return result


def supported(rows, labels):
    return min(len({row.market for row, y in zip(rows, labels, strict=True)
                    if row.usable is not None and y == value}) for value in (0, 1)) >= MIN_CLASS_MARKETS


def weights(rows):
    frequency = Counter(r.market for r in rows)
    return np.array([1 / frequency[r.market] for r in rows])


def raw_scores(vector, model):
    from scipy.special import expit

    return expit(((vector - model["center"]) / model["scale"]) @ model["coef"] + model["intercept"])


def in_scope(family, vector):
    return family != "low_price_late" or (vector[0] <= .10 and vector[2] <= 120 / 900)


def fit_family(fit, calibration, width):
    from sklearn.isotonic import IsotonicRegression
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler

    def matrix(data):
        rows = [r for r, _ in data]
        # Operational precision counts an unresolved forecast against a warning.
        y = np.array([r.usable == 1 for r in rows], dtype=int)
        return rows, np.asarray([v[:width] for _, v in data]), y

    rows, x, y = matrix(fit)
    cal_rows, cx, cy = matrix(calibration)
    if not supported(rows, y) or not supported(cal_rows, cy):
        return None
    w = weights(rows)
    scaler = StandardScaler().fit(x, sample_weight=w)
    estimator = LogisticRegression(C=.3, max_iter=300).fit(
        scaler.transform(x), y, sample_weight=w * len(w) / w.sum())
    model = {"center": scaler.mean_.tolist(), "scale": scaler.scale_.tolist(),
             "coef": estimator.coef_[0].tolist(), "intercept": float(estimator.intercept_[0])}
    probabilities = raw_scores(cx, model)
    if np.ptp(probabilities) < 1e-8:
        return None
    cal = IsotonicRegression(out_of_bounds="nan").fit(probabilities, cy, sample_weight=weights(cal_rows))
    model["calibrator"] = {"raw": cal.X_thresholds_.tolist(), "probability": cal.y_thresholds_.tolist()}
    return model


def predict(artifact, sample, tape, times):
    """Compute matched offline shadow outputs. The existing target artifact is embedded."""
    if sample.horizon != artifact["horizon_s"]:
        raise ValueError("wrong specialist horizon")
    target = target_for(sample, artifact["peak_model"])
    if not economic_target(sample.ask, target, sample.fee_multiplier, artifact["slippage"]):
        return None
    vector = causal_features(sample, tape, times, target)
    if vector is None:
        return None
    result = {}
    for name, model in artifact["families"].items():
        if not in_scope(name, vector):
            result[name] = None
            continue
        raw = float(raw_scores(np.array(vector[:FAMILIES[name]]), model))
        cal = model["calibrator"]
        result[name] = (float(np.interp(raw, cal["raw"], cal["probability"]))
                        if cal["raw"][0] <= raw <= cal["raw"][-1] else None)
    return {"target_price": target, "probability_by_family": result}


def load_model(path, digest, registry_sha256, target_freeze_sha256):
    artifact = json.loads(_pinned(path, digest, 5_000_000))
    if (artifact.get("schema") != SCHEMA or artifact.get("protocol_sha256") != protocol_sha256()
            or artifact.get("registry_sha256") != registry_sha256
            or artifact.get("target_freeze_sha256") != target_freeze_sha256):
        raise ValueError("wrong specialist identity")
    return artifact


def ledger_row(artifact, digest, family, engine, sample, tape, times, *, cutoff, emitted, available):
    """Build a PR #48 row from observed clocks supplied by the shadow recorder."""
    decision = sample.opened + sample.t
    if (not all(_num(t) for t in (cutoff, emitted, available))
            or not artifact["frozen_at"] <= decision - 5 <= cutoff <= emitted <= available <= decision):
        return None
    last = bisect_right(times, sample.t) - 1
    if last < 0 or sample.opened + times[last] > cutoff:
        return None
    output = predict(artifact, sample, tape, times)
    if output is None or family not in output["probability_by_family"]:
        return None
    return {"engine": engine, "ticker": sample.market, "side": sample.side, "model_sha256": digest,
            "probability": output["probability_by_family"][family], "target_price": output["target_price"],
            "input_cutoff": cutoff, "emitted_at": emitted, "available_at": available, "decision_at": decision}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("config", "target-freeze", "out"):
        p.add_argument("--"+name, required=True, type=Path)
        if name != "out":
            p.add_argument("--"+name+"-sha256", required=True)
    a = p.parse_args()
    preflight()
    if a.out.exists():
        raise FileExistsError(a.out)
    config = json.loads(_pinned(a.config, a.config_sha256, 128_000))
    if config.get("schema") != "road94-selective-packet/1":
        raise ValueError("verified PR #46 descriptor required")
    path = Path(config["registry"])
    plan = registry(path, config["registry_sha256"])
    registered = json.loads(_pinned(path, plan.digest, 128_000))
    spec = registered["road94_flip_intelligence"]
    roster = registered["road94_flip_roster"]
    t = utc_now()
    boundary = plan.spans["prospective"][0]
    slippage = spec["slippage_fraction_per_fill"]
    if (not plan.spans["calibration"][1] <= t < boundary
            or spec["protocol_sha256"] != protocol_sha256() or not _num(slippage) or not 0 <= slippage <= .05
            or roster["target"] != TARGET or roster["horizon_s"] != spec["horizon_s"]
            or roster["slippage_fraction_per_fill"] != slippage):
        raise ValueError("wrong registered protocol, slippage or pre-window freeze time")
    frozen = json.loads(_pinned(a.target_freeze, a.target_freeze_sha256, 5_000_000))
    packets = {s: {k: v for k, v in config["packets"][s].items() if k.endswith("_sha256")}
               for s in ("fit", "calibration")}
    if (frozen.get("schema") != "road94-selective-freeze/1" or frozen.get("registry_sha256") != plan.digest
            or frozen.get("protocol_sha256") != target_protocol() or frozen.get("packets") != packets
            or not plan.spans["calibration"][1] <= frozen["frozen_at"] <= t):
        raise ValueError("target freeze does not match the registered development inputs")
    h = spec["horizon_s"]
    peak = frozen["models"][str(h)]["peak_model"]
    all_fit, all_cal = (cases(load_phase(config, plan, phase, t)).get(h, ()) for phase in ("fit", "calibration"))
    fit_opens = sorted({sample.opened for sample, *_ in all_fit})
    if len(fit_opens) < 12:
        raise ValueError("insufficient fit markets")
    cut = fit_opens[len(fit_opens)//2]
    fit = observations((case for case in all_fit if case[0].opened >= cut), peak, slippage)
    calibration = observations(all_cal, peak, slippage)
    models = {}
    for name, width in FAMILIES.items():
        comparable_fit = [(row, vector) for row, vector in fit if in_scope(name, vector)]
        comparable_calibration = [(row, vector) for row, vector in calibration if in_scope(name, vector)]
        if model := fit_family(comparable_fit, comparable_calibration, width):
            models[name] = model
    completed = utc_now()
    if completed >= boundary:
        raise ValueError("training completed after prospective opening")
    blob = _json_bytes({"schema": SCHEMA, "protocol_sha256": protocol_sha256(), "registry_sha256": plan.digest,
                        "target_freeze_sha256": a.target_freeze_sha256, "target": TARGET,
                        "horizon_s": h, "peak_model": peak, "slippage": slippage, "families": models,
                        "status": "FROZEN_RESEARCH_ONLY" if models else "INSUFFICIENT_SUPPORT",
                        "fit_rows": len(fit), "calibration_rows": len(calibration), "frozen_at": completed})
    _new_file(a.out, blob)
    print(sha256(blob).hexdigest())


if __name__ == "__main__":
    main()
