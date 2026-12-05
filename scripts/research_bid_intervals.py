"""Market-clustered uncertainty and adverse executable-bid forecasts for shadow research."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path

import numpy as np

import research_contract_price as contract
from research_lower_price_scalps import DECISION_SLOTS, DELAYS, opportunities
from research_scalp import exit_net, num
from research_scalp3_tpx import markets
from research_scalp_execution_audit import ARRIVAL_WINDOW, first_order_quote
from research_sledgehammer_cohort import MARKET_SECONDS, market_stream, pinned_json, protocol_digest, registry, utc_now
from research_xex import cluster_ci
from verify_sledgehammer_development import audit

HORIZONS = (60, 120, 180, 300)
ALPHA = .2
ADVERSE_NET = -.10
MIN_MARKETS = 10


def protocol_sha256():
    return protocol_digest(Path(__file__).name, "research_sledgehammer_cohort.py", "research_lower_price_scalps.py",
                           "research_scalp_execution_audit.py", "research_scalp.py", "scalp_targets.py",
                           "research_scalp3_tpx.py", "research_contract_price.py", "research_xex.py")


def materialize(tape, delay):
    """One decision-side per reserved slot. Separate missing quotes from misses."""
    results = {h: [] for h in HORIZONS}
    for market in tape:
        for context, rows, times, fees, entry in opportunities(market, delay):
            if context["band"] == "66-70":
                continue
            for horizon in HORIZONS:
                record = {"ticker": context["ticker"], "ask": context["ask"], "side": context["side"],
                          "decision_epoch": context["opened"] + context["decision"],
                          "bid": context["ask"] - context["features"]["spread"], "future": None, "adverse": None,
                          "fee_multiplier": fees}
                if entry is None:
                    record["status"] = "entry_quote_unobserved"
                elif entry[1] > context["ask"] + 1e-9:
                    record["status"] = "entry_limit_missed"
                else:
                    earliest = entry[0] + horizon + delay
                    quote = first_order_quote(rows, times, context["side"], earliest,
                                              min(earliest + ARRIVAL_WINDOW, 899.999))
                    if quote is None:
                        record["status"] = "horizon_bid_unobserved"
                    else:
                        record.update(status="observed", future=quote[1], adverse=exit_net(quote[1], entry[1], fees) <= ADVERSE_NET)
                results[horizon].append(record)
    return results


def band(row):
    return f"{min(4, int(row['bid'] * 5))}|{int(row['ask'] - row['bid'] > .03 + 1e-9)}"


def predict(model, row):
    deltas, p = model["bands"].get(band(row), model["pooled"])
    return np.clip(row["bid"] + np.asarray(deltas), 0, 1), p


def load_shadow(path, sha256, registry_sha256):
    artifact = pinned_json(path, sha256)
    if (artifact["schema"] != "bid-interval-shadow.v1" or artifact["registry_sha256"] != registry_sha256
            or artifact["protocol_sha256"] != protocol_sha256() or artifact["mode"] != "shadow_only"
            or artifact["delay"] not in DELAYS or num(artifact["frozen_at_epoch"], 0) is None
            or set(artifact["models"]) != {str(h) for h in HORIZONS}):
        raise ValueError("invalid shadow artifact provenance")
    for model in artifact["models"].values():
        if model is None:
            continue
        if num(model["interval_pad"], 0, 1) is None or any(num(v, 0, 10) is None for v in model["adverse_fee_multipliers"]):
            raise ValueError("invalid shadow interval or fee evidence")
        for deltas, p in (model["pooled"], *model["bands"].values()):
            if (len(deltas) != 3 or any(num(v, -1, 1) is None for v in deltas) or deltas != sorted(deltas)
                    or num(p, 0, 1) is None):
                raise ValueError("invalid shadow forecast parameters")
    return artifact


def shadow_quote(artifact, *, bid, ask, bid_size, ask_size, received_at, decision, closes, fee_multiplier):
    """Price and adverse heads only, conditional on a simulated fill and horizon bid."""
    if artifact["schema"] != "bid-interval-shadow.v1" or artifact["mode"] != "shadow_only":
        raise ValueError("unsupported shadow model")
    checked = (num(bid, .0001, .9999), num(ask, .20, .65), num(bid_size, 1), num(ask_size, 1),
               num(decision, artifact["frozen_at_epoch"]), num(closes))
    if (None in checked or bid > ask or num(received_at, decision - 5, decision) is None
            or decision - (closes - MARKET_SECONDS) not in DECISION_SLOTS):
        return {"mode": "shadow_only", "horizons": {}}
    output = {}
    for key, model in artifact["models"].items():
        h = int(key)
        if h not in HORIZONS or model is None or decision + h + 2 * (artifact["delay"] + ARRIVAL_WINDOW) >= closes:
            continue
        levels, p = predict(model, {"ask": ask, "bid": bid})
        pad = model["interval_pad"]
        output[h] = {"reference_bid": bid, "estimated_median_bid": float(levels[1]),
                     "bid_interval_80": [max(0., float(levels[0]) - pad), min(1., float(levels[2]) + pad)]}
        fee = num(fee_multiplier, 0, 10)
        if fee is not None and model["adverse_fee_multipliers"] == [fee]:
            output[h].update(unvalidated_adverse_net_estimate=p, adverse_net_threshold=ADVERSE_NET)
    return {"mode": "shadow_only", "horizons": output}


def fit(train, calibration):
    train = [r for r in train if r["future"] is not None]
    calibration = [r for r in calibration if r["future"] is not None]
    if any(len({r["ticker"] for r in sample}) < MIN_MARKETS for sample in (train, calibration)):
        return None

    def summarize(rows):
        change = [r["future"] - r["bid"] for r in rows]
        return [np.quantile(change, (.1, .5, .9)).tolist(), (1 + sum(r["adverse"] for r in rows)) / (2 + len(rows))]

    buckets = defaultdict(list)
    for row in train:
        buckets[band(row)].append(row)
    model = {"pooled": summarize(train), "bands": {k: summarize(rows) for k, rows in buckets.items()
             if len(rows) >= 30 and len({r["ticker"] for r in rows}) >= MIN_MARKETS}}
    worst = defaultdict(float)
    for row in calibration:
        (lower, _, upper), _ = predict(model, row)
        worst[row["ticker"]] = max(worst[row["ticker"]], lower - row["future"], row["future"] - upper)
    rank = math.ceil((len(worst) + 1) * (1 - ALPHA))
    if rank > len(worst):
        return None
    model.update(interval_pad=sorted(worst.values())[rank - 1], calibration_markets=len(worst),
                 fit_markets=len({r["ticker"] for r in train}), adverse_fee_multipliers=sorted({r["fee_multiplier"] for r in train}))
    return model


def score(model, rows):
    counts = Counter(r["status"] for r in rows)
    eligible = [r for r in rows if r["future"] is not None]
    result = {"opportunities": len(rows), "statuses": dict(counts), "observed_markets": len({r["ticker"] for r in eligible})}
    if not eligible or model is None:
        return {**result, "status": "INSUFFICIENT_MODEL_OR_OUTCOMES"}
    actual = np.asarray([r["future"] for r in eligible])
    preds = [predict(model, row) for row in eligible]
    q = np.asarray([p for p, _ in preds])
    adverse = np.asarray([r["adverse"] for r in eligible])
    prob = np.asarray([p for _, p in preds])
    point = np.abs(actual - q[:, 1])
    comparisons = {}
    for key, baseline in (("bid_persistence", [r["bid"] for r in eligible]),
                          ("current_midpoint", [(r["bid"] + r["ask"]) / 2 for r in eligible])):
        delta = point - np.abs(actual - baseline)
        paired = defaultdict(lambda: [0., 0])
        for row, difference in zip(eligible, delta):
            paired[row["ticker"]][0] += float(difference)
            paired[row["ticker"]][1] += 1
        comparisons[key] = {"mae": float(np.abs(actual - baseline).mean()), "paired95": cluster_ci(paired)}

    def interval(lo, hi):
        covered = (lo <= actual) & (actual <= hi)
        all_covered = defaultdict(lambda: True)
        for row, ok in zip(eligible, covered):
            all_covered[row["ticker"]] &= bool(ok)
        width = hi - lo
        penalty = 2 / ALPHA * (np.maximum(lo - actual, 0.) + np.maximum(actual - hi, 0.))
        return {"observed_row_coverage": float(covered.mean()), "simultaneous_market_coverage": sum(all_covered.values()) / len(all_covered),
                "mean_width": float(width.mean()), "mean_interval_score": float((width + penalty).mean())}

    pad = model["interval_pad"]
    return {**result, "status": "SCORED", "observations": len(eligible), "median_mae": float(point.mean()), "baselines": comparisons,
            "raw_interval": interval(q[:, 0], q[:, 2]), "calibrated_interval": interval(np.maximum(0, q[:, 0] - pad), np.minimum(1, q[:, 2] + pad)),
            "adverse_net_threshold": ADVERSE_NET, "verified_adverse": int(adverse.sum()),
            "adverse_brier": float(np.mean((prob - adverse) ** 2)),
            "pooled_adverse_brier": float(np.mean((model["pooled"][1] - adverse) ** 2))}


def add_bundle(parser, name):
    parser.add_argument(f"--{name}", required=True, type=Path)
    parser.add_argument(f"--{name}-sha256", required=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    historical = modes.add_parser("explore")
    add_bundle(historical, "bundle")
    historical.add_argument("--delay", type=int, choices=DELAYS, required=True)
    for name in ("freeze", "evaluate"):
        cmd = modes.add_parser(name)
        cmd.add_argument("--registry", type=Path, required=True)
        cmd.add_argument("--registry-sha256", required=True)
        cmd.add_argument("--artifact", type=Path, required=True)
        if name == "freeze":
            add_bundle(cmd, "fit")
            add_bundle(cmd, "calibration")
            cmd.add_argument("--delay", type=int, choices=DELAYS, required=True)
        else:
            add_bundle(cmd, "prospective")
            cmd.add_argument("--artifact-sha256", required=True)
    args = parser.parse_args()
    try:
        if args.mode == "explore":
            manifest = pinned_json(args.bundle / "manifest.json", args.bundle_sha256)
            audit(args.bundle)
            groups = [{h: [] for h in HORIZONS} for _ in range(3)]
            cut = [contract.epoch(x) for x in (contract.TRAIN_START, contract.CALIBRATION_START, contract.TEST_START, contract.TEST_END)]
            for market in markets([args.bundle / "kalshi.jsonl.gz"], manifest["since"], manifest["until_exclusive"]):
                opened = contract.epoch(market["opens_at"])
                for slot, (lo, hi) in enumerate(zip(cut, cut[1:])):
                    if lo <= opened and opened + 900 < hi:
                        for h, rows in materialize([market], args.delay).items():
                            groups[slot][h].extend(rows)
            train, cal, test = groups
            report = {"status": "EXPLORATORY_REUSED_COHORT", "horizons": {h: score(fit(train[h], cal[h]), test[h]) for h in HORIZONS}}
        else:
            plan = registry(args.registry, args.registry_sha256)
            protocol = protocol_sha256()
            if pinned_json(args.registry, args.registry_sha256).get("bid_protocol_sha256") != protocol:
                raise ValueError("bid protocol differs from the frozen registry")
            start, end = plan.spans["prospective"]
            if args.mode == "freeze":
                now = utc_now()
                if not max(plan.frozen, plan.spans["calibration"][1]) <= now < start:
                    raise ValueError("freeze after calibration and before the prospective opening")
                train = materialize(market_stream(args.fit, args.fit_sha256, plan.spans["fit"]), args.delay)
                cal = materialize(market_stream(args.calibration, args.calibration_sha256, plan.spans["calibration"]), args.delay)
                frozen_models = {h: fit(train[h], cal[h]) for h in HORIZONS}
                frozen = utc_now()
                if frozen >= start:
                    raise ValueError("training overran the prospective opening")
                if not any(frozen_models.values()):
                    raise ValueError("insufficient observed market support; no artifact written")
                artifact = {"schema": "bid-interval-shadow.v1", "registry_sha256": plan.digest, "mode": "shadow_only",
                            "protocol_sha256": protocol,
                            "frozen_at_epoch": frozen, "delay": args.delay, "models": frozen_models,
                            "fit_sha256": args.fit_sha256, "calibration_sha256": args.calibration_sha256}
                raw = (json.dumps(artifact, allow_nan=False, sort_keys=True) + "\n").encode()
                with args.artifact.open("xb") as stream:
                    stream.write(raw)
                report = {"status": "SHADOW_FROZEN", "sha256": hashlib.sha256(raw).hexdigest()}
            else:
                if utc_now() < end:
                    raise ValueError("prospective phase is still sealed")
                artifact = load_shadow(args.artifact, args.artifact_sha256, plan.digest)
                if not max(plan.frozen, plan.spans["calibration"][1]) <= artifact["frozen_at_epoch"] < start:
                    raise ValueError("invalid prospective artifact provenance")
                test = materialize(market_stream(args.prospective, args.prospective_sha256, (start, end)), artifact["delay"])
                report = {"status": "PROSPECTIVE_EVALUATED", "horizons": {h: score(artifact["models"][str(h)], test[h]) for h in HORIZONS}}
        print(json.dumps(report, indent=2, allow_nan=False))
    except (KeyError, TypeError, ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
