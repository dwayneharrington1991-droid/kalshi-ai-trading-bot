"""Fit portable shadow candidates off Oracle from an operator-verified bundle."""
import argparse
import hashlib
import json
import os
from pathlib import Path

import numpy as np

import research_contract_price as contract
import research_scalp_adaptive_targets as adaptive
import research_scalp_hazard as hazard
import scalp_shadow_artifact as shadow
from scalp_targets import load_table
from verify_sledgehammer_development import audit


def fit_bundle(root, expected_manifest, delay, feature, required, with_bids, *, bids_only=False,
               bid_model="linear", bid_horizons=hazard.HORIZONS):
    with_bids = with_bids or bids_only
    manifest_sha = hashlib.sha256((root / "manifest.json").read_bytes()).hexdigest()
    if manifest_sha != expected_manifest:
        raise ValueError("manifest digest differs from the private handoff")
    intake = audit(root)
    if not bids_only and not intake["minimum_hazard_market_counts_present"]:
        raise ValueError("the verified bundle lacks eligible markets or fee evidence")
    if (feature != "base" or with_bids) and not required:
        raise ValueError("multi-engine artifacts require preregistered observed inputs")
    if with_bids and delay not in contract.DELAYS:
        raise ValueError("no contract-price training grid for this reaction delay")
    cutoff = contract.epoch(contract.TEST_END)
    paths = [root / "kalshi.jsonl.gz"]
    inputs = intake["files_verified"]
    books = contract.load_pre_cutoff([root / "books.csv.gz"], "books", cutoff) if "books.csv.gz" in inputs else {}
    cross = contract.load_pre_cutoff([root / "cross.csv.gz"], "cross", cutoff) if "cross.csv.gz" in inputs else {}
    if required and not (books or cross) and not (bids_only and bid_model == "anchored"
                                                   and set(required) <= {"decision_bid", "decision_ask"}):
        raise ValueError("no verified multi-engine features are available")
    table = load_table(Path(__file__).resolve().parents[1] / "research_artifacts/hznp/target_table_v1.json")
    if table is None:
        raise ValueError("frozen target-table digest is unavailable or mismatched")
    groups = adaptive.load_groups(paths, delay, books, cross, table) if not bids_only else None
    flags = [len(contract.INPUTS) + contract.INPUTS.index(name) for name in required]

    def observed(vector):
        return not flags or (vector is not None and all(vector[i] == 0 for i in flags))

    targets, bids = {}, {}
    for objective in adaptive.OBJECTIVES if groups is not None else ():
        pre, cal, later = ([rows[objective] for ctx, rows, _ in group if objective in rows
                            and observed(None if ctx["full"] is None else ctx["full"][len(ctx["base"]):])]
                           for group in groups)
        if len({row["ticker"] for row in later}) < hazard.MIN_MARKETS:
            continue
        fitted = hazard.fit_hazard(pre, cal, feature, "logistic", portable=True)
        if fitted is None:
            continue
        predict, params = fitted
        scores = predict(later)[:, -1]
        known = [(p, y) for p, row in zip(scores, later)
                 if (y := hazard.target_outcome(row, hazard.DEADLINE)) is not None]
        if len({row["ticker"] for row in later if hazard.target_outcome(row, hazard.DEADLINE) is not None}) < hazard.MIN_MARKETS:
            continue
        targets[str(objective)] = {**params, "features": feature, "later_rows": len(later),
                                   "later_verified": len(known),
                                   "later_brier": float(np.mean([(p - y) ** 2 for p, y in known]))}
    if with_bids:
        records = contract.make_samples(paths, books, cross)
        train_end, test_start = contract.epoch(contract.CALIBRATION_START), contract.epoch(contract.TEST_START)
        for horizon in bid_horizons:
            rows = [row for row in records if row["horizon"] == horizon and row["delay"] == delay
                    and row["filled"] and row["future_observed"] and observed(row["x"])]
            train = [row for row in rows if row["opened"] + 900 < train_end]
            test = [row for row in rows if test_start <= row["opened"] and row["opened"] + 900 < cutoff]
            if any(len({row["ticker"] for row in group}) < hazard.MIN_MARKETS for group in (train, test)):
                continue
            bids[str(horizon)] = {}
            actual, test_x = np.asarray([r["future_bid"] for r in test]), contract.design(test)
            if bid_model == "anchored":
                fallback, tables = contract.fit_bid_change_table(train, stratified=True)
            else:
                x, y = contract.design(train), np.asarray([r["future_bid"] for r in train])
            for i, q in enumerate(contract.QUANTILES):
                if bid_model == "anchored":
                    affine = {"kind": "anchored_change", "fallback": float(fallback[i]),
                              "buckets": {k: float(v[i]) for k, v in tables.items()}}
                    predict = shadow.bid_predictor(affine)
                else:
                    predict, affine = contract.fit_quantile(x, y, q, portable=True)
                bids[str(horizon)][str(q)] = {**affine, "later_rows": len(test),
                    "later_pinball": float(np.mean(contract.pinball(actual, predict(test_x), q)))}
    if not (targets or bids):
        raise ValueError("no candidate met observed-data minimums; no artifact written")
    return {"schema": shadow.SCHEMA, "feature_schema": shadow.FEATURE_SCHEMA, "mode": "shadow_only",
            "cohort_end": contract.TEST_END, "bundle_sha256": manifest_sha, "delay": delay,
            "required_features": required, "targets": targets, "bids": bids}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--delay", choices=hazard.DELAYS, type=int, required=True)
    parser.add_argument("--feature", choices=("base", "full", "regime_full"), required=True)
    parser.add_argument("--require-feature", action="append", choices=contract.INPUTS, default=[])
    parser.add_argument("--with-bids", action="store_true")
    parser.add_argument("--bids-only", action="store_true")
    parser.add_argument("--bid-model", choices=("linear", "anchored"), default="linear")
    parser.add_argument("--bid-horizon", action="append", choices=hazard.HORIZONS, type=int)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    try:
        artifact = fit_bundle(args.bundle, args.manifest_sha256, args.delay, args.feature,
                              args.require_feature, args.with_bids or args.bids_only, bids_only=args.bids_only,
                              bid_model=args.bid_model, bid_horizons=args.bid_horizon or hazard.HORIZONS)
        raw = (json.dumps(artifact, allow_nan=False, separators=(",", ":")) + "\n").encode()
        if len(raw) > shadow.MAX_BYTES:
            raise ValueError("trained artifact exceeds the loader size limit")
        with os.fdopen(os.open(args.out, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as stream:
            stream.write(raw)
    except (ValueError, KeyError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps({"status": "SHADOW_CANDIDATE", "sha256": hashlib.sha256(raw).hexdigest(),
                      "targets": list(artifact["targets"]), "bid_horizons": list(artifact["bids"])}))


if __name__ == "__main__":
    main()
