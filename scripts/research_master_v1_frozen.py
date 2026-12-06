"""Freeze portable MASTER v1 heads and score a mature prospective export without refitting."""
import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from research_master_v1 import EXCHANGE_QUOTE_CLOCK, HEADS, MIN_MARKETS, parse_rows
from research_scalp import num
from research_sledgehammer_cohort import pinned_json, protocol_digest, registry, utc_now
from research_xex import cluster_ci

SCHEMA = "master-v1-shadow-head.v1"
MODES = ("price_only", "stack", "interactions")


def protocol_sha256():
    return protocol_digest(Path(__file__).name, "research_master_v1.py", "research_sledgehammer_cohort.py",
                           "research_scalp.py", "research_xex.py")


def features(bid, ask, engines, mode):
    mid = (bid + ask) / 2
    fields = [mid, ask - bid]
    if mode != "price_only":
        fields += list(engines)
    if mode == "interactions":
        fields += [v * (mid - .5) for v in engines]
    return fields


def linear(params, fields):
    return params["intercept"] + sum(w * (x - m) / s for x, w, m, s in
                                     zip(fields, params["weights"], params["center"], params["scale"], strict=True))


def probability(value):
    return 1 / (1 + math.exp(-max(-35., min(value, 35.))))


def predict(artifact, bid, ask, engines):
    """Portable numerical parity path. Caller must supply a validated causal snapshot."""
    validated = [num(v) for v in (bid, ask, *engines)]
    if (None in validated or len(engines) != len(artifact["versions"]) or not 0 < bid <= ask < 1):
        raise ValueError("invalid prediction input")
    result = {}
    target = HEADS[artifact["head"]][2]
    for mode, params in artifact["models"].items():
        raw = linear(params, features(bid, ask, engines, mode))
        if target == "binary":
            slope, intercept = params["calibration"]
            raw = probability(slope * raw + intercept)
        elif target == "bid":
            raw = min(1., max(0., raw))
        elif target == "time":
            raw = min(float(HEADS[artifact["head"]][3]), max(0., raw))
        result[mode] = raw
    return result


def train(fit, calibration, head, versions):
    from sklearn.linear_model import LogisticRegression, Ridge
    from sklearn.preprocessing import StandardScaler

    fit_markets, cal_markets = ({row[0] for row in rows} for rows in (fit, calibration))
    if fit_markets & cal_markets or min(len(fit_markets), len(cal_markets)) < MIN_MARKETS:
        raise ValueError("requires disjoint fit and calibration markets")
    binary = HEADS[head][2] == "binary"
    y_fit, y_cal = ([row[-1] for row in rows] for rows in (fit, calibration))
    if binary and (len(set(y_fit)) != 2 or len(set(y_cal)) != 2):
        raise ValueError("both label classes are required for training and calibration")
    models = {}
    for mode in MODES:
        x_fit, x_cal = (np.asarray([features(*r[1:4], mode) for r in rows]) for rows in (fit, calibration))
        scaler = StandardScaler().fit(x_fit)
        estimator = LogisticRegression() if binary else Ridge()
        estimator.fit(scaler.transform(x_fit), y_fit)
        coeff = estimator.coef_[0] if binary else estimator.coef_
        item = {"intercept": float(np.asarray(estimator.intercept_).reshape(-1)[0]),
                "weights": coeff.tolist(), "center": scaler.mean_.tolist(), "scale": scaler.scale_.tolist()}
        if binary:
            logits = estimator.decision_function(scaler.transform(x_cal)).reshape(-1, 1)
            calibrator = LogisticRegression().fit(logits, y_cal)
            item["calibration"] = [float(calibrator.coef_[0, 0]), float(calibrator.intercept_[0])]
        models[mode] = item
    return {"schema": SCHEMA, "mode": "shadow_only", "head": head, "versions": list(versions.items()), "models": models}


def score(artifact, rows):
    binary = HEADS[artifact["head"]][2] == "binary"
    by_market = {mode: {} for mode in MODES}
    losses = {mode: [] for mode in MODES}
    for ticker, bid, ask, engines, truth in rows:
        preds = predict(artifact, bid, ask, engines)
        evaluated = {mode: (p - truth) ** 2 if binary else abs(p - truth) for mode, p in preds.items()}
        for mode, loss in evaluated.items():
            losses[mode].append(loss)
            error = by_market[mode].setdefault(ticker, [0., 0])
            error[0] += loss - evaluated["price_only"]
            error[1] += 1
    return {"markets": len(by_market["price_only"]), "observed_rows": len(rows),
            "metric": "brier" if binary else "mae",
            "models": {mode: {"value": float(np.mean(values)) if values else None,
                              "delta95_vs_price_only": cluster_ci(by_market[mode])} for mode, values in losses.items()}}


def read_rows(payload, plan, phase, head, versions, clock):
    return parse_rows(payload, plan, phase, head, versions, permit_prospective=True, quote_clock=clock)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="mode", required=True)
    for mode in ("freeze", "evaluate"):
        p = sub.add_parser(mode)
        p.add_argument("--registry", type=Path, required=True)
        p.add_argument("--registry-sha256", required=True)
        p.add_argument("--head", choices=HEADS, required=True)
        p.add_argument("--artifact", type=Path, required=True)
        for phase in (("fit", "calibration") if mode == "freeze" else ("prospective", "artifact")):
            if phase != "artifact":
                p.add_argument(f"--{phase}", type=Path, required=True)
            p.add_argument(f"--{phase}-sha256", required=True)
    args = ap.parse_args()
    try:
        plan = registry(args.registry, args.registry_sha256)
        declaration = pinned_json(args.registry, plan.digest)["master_v1"]
        protocol = protocol_sha256()
        if declaration["frozen_protocol_sha256"] != protocol:
            raise ValueError("MASTER v1 freeze protocol differs from registry")
        source = declaration["versions_by_head"][args.head]
        if not source or any(k not in "ABCDEFGHIJK" or len(k) != 1 or not isinstance(v, str) or not v
                             for k, v in source.items()):
            raise ValueError("invalid master engine/version declaration")
        start, end = plan.spans["prospective"]
        earliest = max(plan.frozen, plan.spans["calibration"][1])
        clock = declaration.get("quote_clock", EXCHANGE_QUOTE_CLOCK)
        provenance = {"head": args.head, "quote_clock": clock, "versions": [list(item) for item in source.items()],
                      "registry_sha256": plan.digest, "protocol_sha256": protocol}
        if args.mode == "freeze":
            if not earliest <= utc_now() < start:
                raise ValueError("freeze after calibration maturity and before prospective opening")
            data = [read_rows(pinned_json(getattr(args, phase), getattr(args, phase + "_sha256")),
                              plan, phase, args.head, source, clock) for phase in ("fit", "calibration")]
            artifact = train(data[0][0], data[1][0], args.head, source)
            frozen = utc_now()
            if not earliest <= frozen < start:
                raise ValueError("training overran the prospective opening")
            artifact.update(provenance, frozen_at=frozen, fit_sha256=args.fit_sha256,
                            calibration_sha256=args.calibration_sha256)
            raw = (json.dumps(artifact, sort_keys=True, allow_nan=False) + "\n").encode()
            with args.artifact.open("xb") as stream:
                stream.write(raw)
            report = {"status": "SHADOW_FROZEN", "sha256": hashlib.sha256(raw).hexdigest()}
        else:
            if utc_now() < end:
                raise ValueError("prospective phase is still sealed")
            artifact = pinned_json(args.artifact, args.artifact_sha256)
            if (any(artifact[k] != v for k, v in provenance.items()) or artifact["schema"] != SCHEMA
                    or artifact["mode"] != "shadow_only" or not earliest <= artifact["frozen_at"] < start):
                raise ValueError("invalid frozen artifact provenance")
            rows, counts = read_rows(pinned_json(args.prospective, args.prospective_sha256),
                                     plan, "prospective", args.head, source, clock)
            report = {"status": "PROSPECTIVE_EVALUATED", "counts": counts, **score(artifact, rows)}
        print(json.dumps(report, allow_nan=False))
    except (KeyError, OSError, ValueError, TypeError) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
