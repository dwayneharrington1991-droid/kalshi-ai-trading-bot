"""Freeze and evaluate joint, executable bid ranges on a new registered cohort."""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from research_bid_intervals import ALPHA, DELAYS, HORIZONS, MIN_MARKETS, add_bundle, band, materialize
from research_scalp import exit_net
from research_sledgehammer_cohort import market_stream, pinned_json, protocol_digest, registry, utc_now

SCHEMA = "joint-executable-bid.v1"


def protocol_sha256():
    return protocol_digest(Path(__file__).name, "research_bid_intervals.py", "research_sledgehammer_cohort.py",
                           "research_lower_price_scalps.py", "research_scalp_execution_audit.py",
                           "research_scalp.py", "scalp_targets.py", "research_scalp3_tpx.py",
                           "research_contract_price.py")


def key(row):
    return row["ticker"], row["decision_epoch"], row["side"]


def raw_range(model, row):
    return np.clip(row["bid"] + np.asarray(model["buckets"].get(band(row), model["pooled"])), 0, 1)


def scales(q, conditional):
    if not conditional:
        return 1., 1.
    return max(.02, q[1] - q[0]), max(.02, q[2] - q[1])


def conformal(models, sample, *, conditional):
    scores = {}
    for h in HORIZONS:
        for row in sample[h]:
            if row["future"] is None:
                continue
            q = raw_range(models[h], row)
            lower_scale, upper_scale = scales(q, conditional)
            ticker = row["ticker"]
            residual = max(0., (q[0] - row["future"]) / lower_scale,
                           (row["future"] - q[2]) / upper_scale)
            scores[ticker] = max(scores.get(ticker, 0.), residual)
    if len(scores) < MIN_MARKETS:
        raise ValueError("insufficient calibration markets")
    rank = math.ceil((len(scores) + 1) * (1 - ALPHA))
    return sorted(scores.values())[rank - 1]


def fit(train, calibration):
    models = {}
    for h in HORIZONS:
        rows = [row for row in train[h] if row["future"] is not None]
        for part in (rows, [row for row in calibration[h] if row["future"] is not None]):
            if len({row["ticker"] for row in part}) < MIN_MARKETS:
                raise ValueError(f"insufficient observed markets at {h} seconds")

        def quantiles(sample):
            return np.quantile([row["future"] - row["bid"] for row in sample], (.1, .5, .9)).tolist()

        buckets = {}
        for row in rows:
            buckets.setdefault(band(row), []).append(row)
        models[h] = {"pooled": quantiles(rows),
                     "buckets": {name: quantiles(part) for name, part in buckets.items()
                                 if len({row["ticker"] for row in part}) >= MIN_MARKETS}}
    return {"models": models, "conditional_pad": conformal(models, calibration, conditional=True),
            "uniform_pad": conformal(models, calibration, conditional=False)}


def forecast(model, row, horizon, *, conditional=True):
    q = raw_range(model["models"][horizon], row)
    a, b = scales(q, conditional)
    pad = model["conditional_pad" if conditional else "uniform_pad"]
    return np.clip([q[0] - a * pad, q[1], q[2] + b * pad], 0, 1)


def score(model, test):
    metrics = {}
    for name, conditional in (("conditional", True), ("uniform", False)):
        coverage = {}
        summaries = {}
        for h in HORIZONS:
            rows = [row for row in test[h] if row["future"] is not None]
            if not rows:
                summaries[h] = {"observations": 0}
                continue
            q = np.asarray([forecast(model, row, h, conditional=conditional) for row in rows])
            actual = np.asarray([row["future"] for row in rows])
            covered = (q[:, 0] <= actual) & (actual <= q[:, 2])
            for row, ok in zip(rows, covered):
                coverage[row["ticker"]] = coverage.get(row["ticker"], True) and bool(ok)
            width = q[:, 2] - q[:, 0]
            penalty = 2 / ALPHA * (np.maximum(q[:, 0] - actual, 0) + np.maximum(actual - q[:, 2], 0))
            summaries[h] = {"observations": len(rows), "coverage": float(covered.mean()),
                            "mean_width": float(width.mean()), "interval_score": float((width + penalty).mean()),
                            "median_mae": float(np.mean(abs(actual - q[:, 1]))),
                            "persistence_mae": float(np.mean(abs(actual - [row["bid"] for row in rows]))),
                            "midpoint_mae": float(np.mean(abs(actual - [(r["bid"] + r["ask"]) / 2 for r in rows])))}
        metrics[name] = {"markets_covered_on_all_observed_horizons": sum(coverage.values()),
                         "markets_with_any_outcome": len(coverage), "horizons": summaries}
    all_rows = {h: {key(row): row for row in test[h]} for h in HORIZONS}
    eligible = all_rows[HORIZONS[0]]
    metrics["entry"] = {policy: economics(model, all_rows, eligible, policy)
                        for policy in ("conditional_floor", "unconditional_120s", "persistence_floor")}
    metrics["horizon_observation_status"] = {h: dict(Counter(r["status"] for r in test[h])) for h in HORIZONS}
    return metrics


def economics(model, rows_by_horizon, eligible, policy):
    counts = Counter()
    net = []
    selected_markets = set()
    for identity, row in sorted(eligible.items(), key=lambda pair: pair[0][1]):
        ask, fees = row["ask"], row["fee_multiplier"]
        # Conservative cost is the previously displayed limit, even if replay obtained price improvement.
        if policy == "conditional_floor":
            floor, horizon = max((exit_net(forecast(model, row, h)[0], ask, fees), -h) for h in HORIZONS)
            horizon = -horizon
        elif policy == "persistence_floor":
            floor, horizon = exit_net(row["bid"], ask, fees), 120
        else:
            floor, horizon = math.inf, 120
        if floor <= 0:
            counts["wait"] += 1
            net.append(0.)
            continue
        selected_markets.add(row["ticker"])
        realized = rows_by_horizon[horizon][identity]
        status = realized["status"]
        counts[status] += 1
        if status == "observed":
            value = exit_net(realized["future"], ask, fees)
            counts["profitable" if value > 0 else "not_profitable"] += 1
        elif status == "entry_limit_missed":
            value = 0.
        else:
            value = exit_net(0., ask, fees)  # Unobserved entry/exit paths carry full downside.
        net.append(value)
    equity = np.cumsum([0., *net])
    return {"opportunities": len(eligible), "selected": len(eligible) - counts["wait"],
            "selected_markets": len(selected_markets), "counts": dict(counts),
            "net_lower_bound_per_opportunity": float(equity[-1] / len(eligible)) if eligible else None,
            "max_drawdown_on_conservative_path": float((np.maximum.accumulate(equity) - equity).max())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    for mode in ("freeze", "evaluate"):
        p = sub.add_parser(mode)
        p.add_argument("--registry", type=Path, required=True)
        p.add_argument("--registry-sha256", required=True)
        p.add_argument("--artifact", type=Path, required=True)
        if mode == "freeze":
            add_bundle(p, "fit")
            add_bundle(p, "calibration")
            p.add_argument("--delay", type=int, choices=DELAYS, required=True)
        else:
            add_bundle(p, "prospective")
            p.add_argument("--artifact-sha256", required=True)
    args = parser.parse_args()
    try:
        plan = registry(args.registry, args.registry_sha256)
        protocol = protocol_sha256()
        if pinned_json(args.registry, plan.digest).get("joint_bid_protocol_sha256") != protocol:
            raise ValueError("joint bid protocol differs from registry")
        start, end = plan.spans["prospective"]
        earliest = max(plan.spans["calibration"][1], plan.frozen)
        if args.mode == "freeze":
            if not earliest <= utc_now() < start:
                raise ValueError("freeze after calibration maturity and before prospective opening")
            train = materialize(market_stream(args.fit, args.fit_sha256, plan.spans["fit"]), args.delay)
            cal = materialize(market_stream(args.calibration, args.calibration_sha256, plan.spans["calibration"]), args.delay)
            model = fit(train, cal)
            frozen = utc_now()
            if not earliest <= frozen < start:
                raise ValueError("fitting completed outside the freeze window")
            artifact = {"schema": SCHEMA, "mode": "shadow_only", "registry_sha256": plan.digest,
                        "protocol_sha256": protocol, "frozen_at": frozen, "delay": args.delay,
                        "fit_sha256": args.fit_sha256, "calibration_sha256": args.calibration_sha256, "model": model}
            raw = (json.dumps(artifact, allow_nan=False, sort_keys=True) + "\n").encode()
            with args.artifact.open("xb") as file:
                file.write(raw)
            result = {"status": "SHADOW_FROZEN", "sha256": hashlib.sha256(raw).hexdigest()}
        else:
            if utc_now() < end:
                raise ValueError("prospective phase is still sealed")
            artifact = pinned_json(args.artifact, args.artifact_sha256)
            if (artifact["schema"] != SCHEMA or artifact["mode"] != "shadow_only"
                    or artifact["registry_sha256"] != plan.digest or artifact["protocol_sha256"] != protocol
                    or not earliest <= artifact["frozen_at"] < start or artifact["delay"] not in DELAYS):
                raise ValueError("invalid joint artifact provenance")
            model = artifact["model"]
            model["models"] = {int(h): v for h, v in model["models"].items()}
            test = materialize(market_stream(args.prospective, args.prospective_sha256, (start, end)), artifact["delay"])
            result = {"status": "PROSPECTIVE_EVALUATED", **score(model, test)}
        print(json.dumps(result, allow_nan=False, indent=2))
    except (KeyError, OSError, TypeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
