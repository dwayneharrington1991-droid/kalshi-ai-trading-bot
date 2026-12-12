"""Fresh-cohort supervised classifiers for executable large-movement targets."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path

import numpy as np

from registry_fingerprints import closure
from research_engine_c_streamed import preflight
from research_lower_price_scalps import DELAYS, load_verified_flow
from research_master_coordination import guard_cohort
from research_road90 import (HORIZONS, MIN_MARKETS, collect, fields, index_engines, matched_random, markets_count,
                             phase_quotes, purged, scores, target_economics, train_forecasts)
from research_road90_setups import SETUPS, WINDOWS
from research_sledgehammer_cohort import pinned_json, registry, utc_now
from research_xex import cluster_ci

TARGETS = (20, 25, 30, 35, 40)
FAMILIES = {"quotes": (), "book": ("book",), "reference_proxy": ("proxy_reference",),
            "executed_flow": ("flow",), "all_available_families": ("book", "proxy_reference", "flow"),
            "fast_setups": ("setup_fast",), "slow_setups": ("setup_slow",),
            "spot_flow_setups": ("setup_flow",), "complementary_quotes": ("complement",)}
CUTS = (.50, .55, .60, .65, .70, .75, .80, .85, .90)
MIN_TRADE_MARKETS = 20


def protocol_sha256():
    files = closure((Path(__file__).stem,))
    return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode("ascii")).hexdigest()


def flow_projection(path, digest, receipt, receipt_sha, model, phase):
    manifest = pinned_json(receipt, receipt_sha)
    if (manifest.get("schema") != "road90-received-flow.v1" or manifest.get("phase") != phase
            or manifest.get("registry_sha256") != model.digest or manifest.get("flow_sha256") != digest
            or manifest.get("timestamp_semantics") != "closed_bucket_received_at"):
        raise ValueError("flow receipt must attest to closed-bucket receipt clock and phase")
    if path.is_symlink() or path.stat().st_size != manifest["bytes"]:
        raise ValueError("standalone flow projection size mismatch")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError("flow projection checksum mismatch")
    series = load_verified_flow(path)
    lo, hi = model.spans[phase]
    if any(any(t < lo or t >= hi for t in x.times) for x in series.values()):
        raise ValueError("verified flow rows cross the phase boundaries")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError("flow projection changed during read")
    return series


def ready(rows, keys):
    return [r for r in rows if all(r.get(k) is not None for k in keys)]


def focus_band(rows):
    return [r for r in rows if .35 <= r["ask"] <= .45]


def hgb_predict(train, assessment, head, keys):
    from sklearn.ensemble import HistGradientBoostingClassifier

    def vector(r):
        return fields(r, ()) + [value for key in keys for value in r[key]]

    observed = [r for r in train if head in r["labels"]]
    y = [r["labels"][head] for r in observed]
    if not assessment or markets_count(observed) < MIN_MARKETS or len(set(y)) < 2:
        return None
    estimator = HistGradientBoostingClassifier(max_iter=120, learning_rate=.05, max_leaf_nodes=15,
                                               min_samples_leaf=40, early_stopping=False, random_state=0)
    return estimator.fit([vector(r) for r in observed], y).predict_proba([vector(r) for r in assessment])[:, 1]


def economic_rows(rows, cents):
    result = []
    for r in rows:
        net = r["labels"].get(f"gross_net_{cents}c")
        result.append({"ticker": r["ticker"], "lower": net if net is not None else -r["risk_bound"]})
    return result


def forward_oof(rows, predict):
    output = np.full(len(rows), np.nan)
    for block in np.array_split(sorted({r["open"] for r in rows}), 4)[1:]:
        if not len(block):
            continue
        times = set(block)
        idx = [i for i, row in enumerate(rows) if row["open"] in times]
        p = predict(purged(rows, block[0]), [rows[i] for i in idx])
        if p is not None:
            output[idx] = p
    return output


def choose_cut(rows, probabilities, cents):
    actual = economic_rows(rows, cents)
    qualified = []
    for cut in CUTS:
        selected = [record for record, p in zip(actual, probabilities) if p >= cut]
        if len({r["ticker"] for r in selected}) >= MIN_TRADE_MARKETS:
            mean = sum(r["lower"] for r in selected) / len(selected)
            if mean > 0:
                markets = defaultdict(lambda: [0., 0])
                for record in selected:
                    totals = markets[record["ticker"]]
                    totals[0] += record["lower"]
                    totals[1] += 1
                interval = cluster_ci(markets)
                if interval is not None and interval[0] > 0:
                    qualified.append((mean, cut))
    return max(qualified)[1] if qualified else None


def policy(fit, assessment, predict, p, cents):
    past = forward_oof(fit, predict)
    cut = choose_cut(fit, past, cents)
    selected = {} if cut is None else {i: cents for i, probability in enumerate(p) if probability >= cut}
    expected = matched_random(economic_rows(assessment, cents), np.ones(len(assessment), dtype=bool),
                              [i in selected for i in range(len(assessment))])
    return {"training_oof_observations": int(np.isfinite(past).sum()), "past_only_threshold": cut,
            "assessment": target_economics(assessment, selected)["all"], "matched_random": expected}


def setup_cases(rows, cents):
    """Descriptive same-context case/control counts. Pair before opening any outcome label."""
    result = {}
    hit, net = f"gross_hit_{cents}c", f"gross_net_{cents}c"
    coverage_groups = defaultdict(list)
    for row in rows:
        if row.get("setup_context") is not None:
            coverage_groups[row["setup_context"]].append(row)
    for width in WINDOWS:
        for i, setup in enumerate(SETUPS):
            matches = []
            qualified = 0
            for group in coverage_groups.values():
                available = [r for r in group if width in r.get("setup_flags", {})]
                present = [r for r in available if r["setup_flags"][width][i]]
                absent = [r for r in available if not r["setup_flags"][width][i]]
                qualified += len(present)
                for case in present:
                    choice = next((j for j, ref in enumerate(absent) if ref["ticker"] != case["ticker"]), None)
                    if choice is not None:
                        matches.append((case, absent.pop(choice)))
            known_hits = [(x["labels"][hit], y["labels"][hit]) for x, y in matches
                          if hit in x["labels"] and hit in y["labels"]]
            known_net = [x["labels"][net] - y["labels"][net] for x, y in matches
                         if net in x["labels"] and net in y["labels"]]
            result[f"{width}s/{setup}"] = {"recognized": qualified, "matched": len(matches),
                                        "matched_observed_hit_pairs": len(known_hits),
                                        "hit_rate_case": sum(x for x, _ in known_hits) / len(known_hits) if known_hits else None,
                                        "hit_rate_control": sum(y for _, y in known_hits) / len(known_hits) if known_hits else None,
                                        "matched_observed_net_pairs": len(known_net),
                                        "observed_net_difference": sum(known_net) / len(known_net) if known_net else None}
    return result


def compare(fit, assessment, cents, names):
    if not assessment or not fit:
        return {"status": "NO_ELIGIBLE_ROWS"}
    if {r["ticker"] for r in fit} & {r["ticker"] for r in assessment}:
        raise ValueError("overlapping training and assessment markets")
    fit = purged(fit, min(r["open"] for r in assessment))
    target = f"gross_hit_{cents}c"
    result = {}
    for family, keys in FAMILIES.items():
        train = ready(fit, keys)
        observed = ready(assessment, keys)
        base = hgb_predict(train, observed, target, ())
        enhanced = hgb_predict(train, observed, target, keys) if keys and base is not None else base
        if base is None:
            result[family] = {"status": "INSUFFICIENT_COVERAGE", "rows": len(observed)}
            continue
        forecasts = {"quote_logistic": train_forecasts(train, observed, target, ()).get("quote_logistic"),
                     "quote_hgb": base}
        if keys:
            forecasts[family] = enhanced
        fitted = lambda a, b: hgb_predict(a, b, target, keys)
        result[family] = {"coverage": len(observed) / len(assessment), "rows": len(observed),
                          "metrics": scores(observed, target, forecasts),
                          "candidate_policy": policy(train, observed, fitted, enhanced, cents)}
        if keys:
            result[family]["matched_quote_policy"] = policy(
                train, observed, lambda a, b: hgb_predict(a, b, target, ()), base, cents)
    if names:
        complete = lambda rows: [r for r in rows if all(name in r["engines"] for name in names)]
        train, observed = complete(fit), complete(assessment)

        def master(a, b):
            return train_forecasts(a, b, target, names).get("master_oof")

        stack = train_forecasts(train, observed, target, names)
        p = stack.get("master_oof")
        base = hgb_predict(train, observed, target, ()) if p is not None else None
        variants = {name: stack[name] for name in ("master_oof", "master_oof_diverse", "master_oof_liquidity_regime")
                    if name in stack}
        result["master"] = ({"rows": len(observed), "status": "INSUFFICIENT_COVERAGE"} if base is None else
                            {"rows": len(observed), "coverage": len(observed) / len(assessment),
                             "metrics": scores(observed, target,
                                               {"quote_logistic": train_forecasts(train, observed, target, ())["quote_logistic"],
                                                "quote_hgb": base, **variants}),
                             "candidate_policy": policy(train, observed, master, p, cents),
                             "matched_quote_policy": policy(train, observed,
                                                            lambda a, b: hgb_predict(a, b, target, ()), base, cents)})
    return {"status": "DEVELOPMENT_ONLY", "assessment_rows": len(assessment),
            "assessment_markets": markets_count(assessment), "families": result,
            "descriptive_setup_cases": setup_cases(assessment, cents)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", required=True, type=Path)
    parser.add_argument("--registry-sha256", required=True)
    parser.add_argument("--delay", choices=DELAYS, type=int, action="append")
    for phase in ("fit", "calibration"):
        for kind in ("quotes", "engines", "flow", "flow-receipt"):
            parser.add_argument(f"--{phase}-{kind}", type=Path, required=kind == "quotes")
            parser.add_argument(f"--{phase}-{kind}-sha256", required=kind == "quotes")
    a = parser.parse_args()
    try:
        plan = registry(a.registry, a.registry_sha256)
        guard_cohort(plan)
        spec = pinned_json(a.registry, plan.digest)["road90_breakthrough"]
        versions = spec["engine_versions"]
        if (spec["protocol_sha256"] != protocol_sha256()
                or any(len(k) != 1 or k not in "ABCDEFGHIJK" or not isinstance(v, str) or not v for k, v in versions.items())):
            raise ValueError("invalid registered breakthrough experiment")
        if not max(plan.frozen, plan.spans["calibration"][1]) <= utc_now() < plan.spans["prospective"][0]:
            raise ValueError("only released development data in the registered gap are allowed")
        preflight()
        engines, flow = {}, {}
        for phase in ("fit", "calibration"):
            def pair(kind):
                result = getattr(a, f"{phase}_{kind}"), getattr(a, f"{phase}_{kind}_sha256")
                if bool(result[0]) != bool(result[1]):
                    raise ValueError(f"{kind} needs both path and digest")
                return result
            engine_packet = pair("engines")
            if bool(engine_packet[0]) != bool(versions):
                raise ValueError("pinned engine inputs must be available for both registered phases")
            engines[phase] = index_engines(pinned_json(*engine_packet), plan, phase, versions) if versions else {}
            flow_packet, flow_receipt = pair("flow"), pair("flow_receipt")
            if bool(flow_packet[0]) != bool(flow_receipt[0]) or bool(flow_packet[0]) != spec["include_flow"]:
                raise ValueError("flow must be declared and have a separate pinned receipt for both phases")
            flow[phase] = flow_projection(*flow_packet, *flow_receipt, plan, phase) if flow_packet[0] else None
        output = {}
        for delay in sorted(set(a.delay or DELAYS)):
            fit, assessment = [collect(phase_quotes(getattr(a, f"{p}_quotes"), getattr(a, f"{p}_quotes_sha256"), plan, p),
                                       delay, engines[p], flow[p], setups=True) for p in ("fit", "calibration")]
            horizons = {}
            for h in HORIZONS:
                train_rows, assessment_rows = focus_band(fit[h]), focus_band(assessment[h])
                horizons[h] = {c: compare(train_rows, assessment_rows, c, tuple(versions)) for c in TARGETS}
            output[delay] = horizons
        print(json.dumps({"mode": "development_only", "band": "35-45", "registry_sha256": plan.digest,
                          "by_delay": output}, allow_nan=False))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
