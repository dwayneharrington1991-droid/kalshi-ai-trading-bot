"""Matched causal feature-family ablations on registered development data only."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

import numpy as np

from research_bid_intervals import DELAYS, HORIZONS
from research_engine_c_streamed import preflight
from research_joint_temporal import MIN_MARKETS, opportunities
from research_scalp import num
from research_sledgehammer_cohort import market_stream, pinned_json, protocol_digest, registry, utc_now
from research_xex import cluster_ci

# Each manifest declares the exact producer version, data source digest and units.
FAMILIES = {
    "flow": (15, ("executed_pressure_acceleration", "cvd_price_divergence")),
    "displayed_depth": (5, ("imbalance", "absorption_proxy", "replenishment", "withdrawal")),
    "cross_venue": (10, ("mid_dislocation_bps", "lead_return_bps")),
    "volatility": (10, ("realized_volatility_ratio", "prior_range_bps")),
    "derivatives": (180, ("basis_bps", "funding", "open_interest_change", "liquidation_pressure")),
}


def protocol_sha256():
    return protocol_digest(Path(__file__).name, "research_joint_temporal.py", "research_causal_pressure.py",
                           "research_lower_price_scalps.py", "research_scalp_execution_audit.py",
                           "research_sledgehammer_cohort.py", "research_xex.py")


def align(data, packet, registry_sha, phase, declarations):
    if (packet["schema"] != "temporal-causal-features.v1" or packet["registry_sha256"] != registry_sha
            or packet["phase"] != phase or packet["producers"] != declarations):
        raise ValueError("feature packet provenance mismatch")
    valid_keys = set(data["identities"])
    keyed = {}
    for row in packet["rows"]:
        key = row["ticker"], row["side"], row["decision_at"]
        if key not in valid_keys or key in keyed:
            raise ValueError("unknown or repeated feature decision identity")
        if any(k not in declarations for k in row["families"]):
            raise ValueError("unregistered feature family")
        keyed[key] = row["families"]
    grouped, counts = {}, Counter()
    for family in declarations:
        age, names = FAMILIES[family]
        features = np.full((len(data["identities"]), len(names)), np.nan)
        for i, key in enumerate(data["identities"]):
            row = keyed.get(key, {}).get(family)
            if row is None:
                continue
            cutoff = key[-1]
            receipt = num(row.get("received_at"), cutoff - age, cutoff)
            event = num(row.get("latest_input_at"), cutoff - age, receipt) if receipt is not None else None
            values = [num(row["values"].get(name)) for name in names]
            if event is not None and None not in values:
                features[i] = values
                counts[family] += 1
        grouped[family] = features
    return grouped, dict(counts)


def compare(fit, cal, features_fit, features_cal):
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    groups = tuple(features_fit)
    if not groups or set(groups) != set(features_cal) or set(fit["markets"]) & set(cal["markets"]):
        raise ValueError("feature families or market phases do not match")
    result = {}
    for k, horizon in enumerate(HORIZONS):
        shapes = []
        for data, features in ((fit, features_fit), (cal, features_cal)):
            y = data["y"][:, k]
            usable = np.isfinite(y)
            for name in groups:
                usable &= np.isfinite(features[name]).all(axis=1)
            market_ids = np.asarray(data["markets"])[usable]
            shapes.append((data["x"][usable].reshape(sum(usable), -1) if usable.any() else None,
                           data["quotes"][usable, 0], y[usable], market_ids, usable))
        n_fit, n_cal = (len(set(x[3])) for x in shapes)
        summary = {"fit_markets": n_fit, "calibration_markets": n_cal, "fit_observed_rows": len(shapes[0][2]),
                   "calibration_observed_rows": len(shapes[1][2]), "calibration_opportunities": len(cal["y"])}
        if min(n_fit, n_cal) < MIN_MARKETS:
            result[horizon] = {**summary, "status": "INSUFFICIENT_COMMON_SUPPORT"}
            continue
        (base_fit, entry_fit, y_fit, _, in_fit), (base_cal, entry_cal, y_cal, markets, in_cal) = shapes
        baseline = np.abs(y_cal - entry_cal)
        errors = {"bid_persistence": float(baseline.mean())}
        base_residual = y_fit - entry_fit
        quote_error = None
        for name, family_set in (("quote_only", ()), *((name, (name,)) for name in groups), ("combined", groups)):
            train = np.column_stack((base_fit, *(features_fit[f][in_fit] for f in family_set)))
            check = np.column_stack((base_cal, *(features_cal[f][in_cal] for f in family_set)))
            fitted = make_pipeline(StandardScaler(), Ridge(alpha=1.)).fit(train, base_residual)
            error = np.abs(np.clip(entry_cal + fitted.predict(check), 0., 1.) - y_cal)
            if quote_error is None:
                quote_error = error
            paired = defaultdict(lambda: [0., 0])
            for ticker, delta in zip(markets, error - quote_error):
                paired[ticker][0] += float(delta)
                paired[ticker][1] += 1
            errors[name] = {"mae": float(error.mean()), "delta_vs_quote_only_ci95": cluster_ci(paired)}
        result[horizon] = {**summary, "status": "CALIBRATION_DIAGNOSTIC_ONLY", "errors": errors}
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--registry", type=Path, required=True)
    ap.add_argument("--registry-sha256", required=True)
    for phase in ("fit", "calibration"):
        for name in (phase, f"{phase}-features"):
            ap.add_argument(f"--{name}", type=Path, required=True)
            ap.add_argument(f"--{name}-sha256", required=True)
    args = ap.parse_args()
    try:
        plan = registry(args.registry, args.registry_sha256)
        cfg = pinned_json(args.registry, plan.digest)["joint_temporal_ablation"]
        delay, declarations = cfg["delay"], cfg["producers"]
        if (cfg["protocol_sha256"] != protocol_sha256() or delay not in DELAYS
                or not declarations or not declarations.keys() <= FAMILIES.keys()):
            raise ValueError("independent ablation registration required")
        if not max(plan.frozen, plan.spans["calibration"][1]) <= utc_now() < plan.spans["prospective"][0]:
            raise ValueError("ablation available only in the development window")
        preflight()
        reports = []
        for phase in ("fit", "calibration"):
            data = opportunities(market_stream(getattr(args, phase), getattr(args, phase + "_sha256"), plan.spans[phase]), delay)
            features = pinned_json(getattr(args, phase + "_features"), getattr(args, phase + "_features_sha256"))
            channels, coverage = align(data, features, plan.digest, phase, declarations)
            reports.append((data, channels, coverage))
        result = compare(reports[0][0], reports[1][0], reports[0][1], reports[1][1])
        print(json.dumps({"status": "DEVELOPMENT_CALIBRATION_DIAGNOSTIC", "horizons": result,
                          "coverage": {"fit": reports[0][2], "calibration": reports[1][2]}}, allow_nan=False))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
