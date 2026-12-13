"""Compare frozen receipt-time BTC intelligence with Kalshi executable reversal baselines."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from registry_fingerprints import closure
from research_engine_c_streamed import preflight
from research_master_coordination import guard_cohort
from research_road90 import phase_quotes
from research_road90_dynamic_flip import MAX_ROWS, band, rows
from research_road90_phase2_master_runner import _json_bytes, _new_file, _num, _pinned
from research_road90_reversal_events import HORIZONS, NEW_RECORDING_START
from research_road90_settlement_scenario import Rule, Tick, estimate
from research_scalp_execution_audit import DELAYS
from research_sledgehammer_cohort import pinned_json, registry, utc_now

SCHEMA = "road90-kalshi-bridge/1"
PHASES = ("fit", "calibration", "prospective")
FAMILIES = ("price", "momentum", "btc", "book", "book_btc", "combined", "nonlinear_combined")
PRIMARY = (("book_btc", "book"), ("combined", "book_btc"), ("nonlinear_combined", "combined"))
CUT = .70
MAX_BYTES = 32 * 1024 * 1024


@dataclass(frozen=True)
class Context:
    ticker: str
    at: float
    btc_event: float
    btc_receipt: float
    btc_emitted: float
    btc_available: float
    p5: float
    p10: float
    reference: Tick
    average: tuple
    volatility: tuple


def attach(sample, inputs, rule):
    """Attach same-decision information with independently enforced BTC and index clocks."""
    if inputs is None:
        return None, "missing_context"
    at = sample.opened + sample.t
    if (rule.ticker != sample.market or inputs.ticker != sample.market or inputs.at != at
            or rule.close != sample.opened + 900):
        raise ValueError("bridge market or decision does not match")
    clocks = (inputs.btc_event, inputs.btc_receipt, inputs.btc_emitted, inputs.btc_available)
    if (not all(_num(x) for x in (*clocks, inputs.p5, inputs.p10))
            or not 0 <= inputs.p5 <= 1 or not 0 <= inputs.p10 <= 1
            or not at - 3 <= clocks[0] <= clocks[1] <= clocks[2] <= clocks[3] <= at):
        return None, "btc_late_stale_or_invalid"
    reference = inputs.reference
    volatility = (*inputs.volatility, reference)
    if (len(volatility) != 7 or type(reference.event_t) is not int
            or any(tick.index != rule.official_index or type(tick.event_t) is not int
                   or tick.event_t != reference.event_t - (6 - i) * 5
                   or not _num(tick.receipt_t) or not tick.event_t <= tick.receipt_t <= min(at, tick.event_t + 5)
                   or not _num(tick.price) or tick.price <= 0 for i, tick in enumerate(volatility))):
        return None, "official_volatility_unavailable"
    sigma = np.sqrt(sum((b.price - a.price) ** 2 for a, b in zip(volatility, volatility[1:])) / 30)
    scenario = estimate(rule, decision=at, reference=reference, average_ticks=inputs.average,
                        sigma_per_sqrt_sec=float(sigma))
    if scenario["p_up"] is None:
        return None, scenario["status"]
    side = 1 if sample.side == "UP" else -1
    distance = side * (scenario["projected_mean"] / rule.strike - 1) * 10_000
    uncertainty = scenario["projected_standard_deviation"] / rule.strike * 10_000
    return ((side * (inputs.p5 - .5), side * (inputs.p10 - .5),
             distance, uncertainty, side * (scenario["p_up"] - .5),
             scenario["observed_sample_count"] / rule.sample_count), "matched")


def _matrix(matched, family):
    data = []
    for sample, context in matched:
        book = sample.features
        price = (*book[:4], float(sample.side == "UP"))
        values = {
            "price": price, "momentum": (*price, *book[6:11]),
            "btc": context[:2], "book": (*price, *book[4:]),
            "book_btc": (*price, *book[4:], *context[:2]),
            "combined": (*price, *book[4:], *context),
            "nonlinear_combined": (*price, *book[4:], *context),
        }
        data.append(values[family])
    return np.asarray(data)


def _known(sample):
    return sample.developing or sample.prior_rebound or sample.reversal_known


def _target(sample):
    return int(sample.event is not None and not (sample.developing or sample.prior_rebound))


def _key(sample):
    return sample.market, sample.side, sample.segment, sample.event


def warning_metrics(matched, values):
    """Repeated warnings count toward notification burden. Recall counts distinct events."""
    eligible = {_key(s) for s, _ in matched if _target(s)}
    detected, leads = set(), []
    counts, potential, fresh_quote = Counter(), Counter(), Counter()
    for (sample, _), probability in zip(matched, values, strict=True):
        if probability < CUT:
            continue
        if sample.developing or sample.prior_rebound:
            counts["existing_or_late"] += 1
        elif not _known(sample):
            counts["unverifiable"] += 1
        elif not _target(sample):
            counts["false"] += 1
        elif _key(sample) in detected:
            counts["repeat"] += 1
        else:
            detected.add(_key(sample))
            counts["advance"] += 1
            lead = sample.event - sample.t
            leads.append(lead)
            for delay in DELAYS:
                arrival = sample.t + delay
                potential[delay] += arrival < sample.event
                # Require a new receipt and a usable snapshot before onset.
                # The historical packet has no delivery clock.
                fresh_quote[delay] += any(
                    arrival <= q.received <= q.observed < sample.event
                    and q.observed <= arrival + 5 and q.ask <= sample.ask and q.ask_depth >= 1
                    for q in sample.future
                )
    attempted = sum(counts.values())
    verified = attempted - counts["unverifiable"]
    return {"decisions": len(matched), "warnings": attempted,
            "coverage": attempted / len(matched) if matched else None, "counts": dict(counts),
            "precision_including_repeat_burden": len(detected) / verified if verified else None,
            "precision_lower_bound_if_unresolved_wrong": len(detected) / attempted if attempted else None,
            "events": len(eligible), "missed_events": len(eligible - detected),
            "recall": len(detected) / len(eligible) if eligible else None,
            "median_exchange_replay_lead_s": float(np.median(leads)) if leads else None,
            "manual_delay_upper_bound_without_delivery": {d: potential[d] for d in DELAYS},
            "fresh_pre_onset_quote_without_delivery": {d: fresh_quote[d] for d in DELAYS}}


def _weights(matched):
    counts = Counter(s.market for s, _ in matched)
    scale = len(matched) / len(counts)
    return np.asarray([scale / counts[s.market] for s, _ in matched])


def _loss_delta(known, challenger, baseline, seed):
    differences = defaultdict(list)
    for ((sample, _), new, old) in zip(known, challenger, baseline, strict=True):
        differences[sample.market].append((new - _target(sample)) ** 2 - (old - _target(sample)) ** 2)
    deltas = np.asarray([np.mean(values) for values in differences.values()])
    if len(deltas) < 20:
        return {"markets": len(deltas), "delta": float(deltas.mean()) if len(deltas) else None, "interval": None}
    rng = np.random.default_rng(seed)
    draws = np.array([rng.choice(deltas, len(deltas)).mean() for _ in range(4000)])
    alpha = .05 / (len(HORIZONS) * len(PRIMARY) * 2)
    return {"markets": len(deltas), "delta": float(deltas.mean()),
            "interval": np.quantile(draws, [alpha, 1 - alpha]).tolist()}


def evaluate(fit, calibration, assessment, horizon, emit):
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler

    prior_markets = set()
    last_close = float("-inf")
    for batch in (fit, calibration, assessment):
        keys = {(s.market, s.side, s.t) for s, _ in batch}
        markets = {s.market for s, _ in batch}
        if (len(keys) != len(batch) or prior_markets & markets
                or any(s.opened < last_close or s.horizon != horizon for s, _ in batch)):
            raise ValueError("bridge replay requires distinct chronological decisions at one horizon")
        prior_markets.update(markets)
        if batch:
            last_close = max(s.opened + 900 for s, _ in batch)
    training, tuning = ([r for r in batch if _known(r[0])] for batch in (fit, calibration))
    if (not assessment or any(
        len({s.market for s, _ in batch if _target(s) == label}) < 5
        for batch in (training, tuning) for label in (0, 1)
    )):
        return {"status": "INSUFFICIENT_MATCHED_CLASS_SUPPORT", "matched_decisions": len(assessment)}

    predictions = {}
    labels = lambda batch: [_target(s) for s, _ in batch]
    fit_weights, calibration_weights = _weights(training), _weights(tuning)
    predictions["historical_frequency"] = np.repeat(np.average(labels(training), weights=fit_weights), len(assessment))
    # Strict bid persistence implies no future confirmed +2c rebound.
    predictions["bid_persistence"] = np.zeros(len(assessment))
    for family in FAMILIES:
        x = _matrix(training, family)
        transform = StandardScaler().fit(x)
        model = (HistGradientBoostingClassifier(max_iter=50, max_leaf_nodes=7, min_samples_leaf=30,
                                               l2_regularization=2., early_stopping=False, random_state=90235)
                 if family == "nonlinear_combined" else LogisticRegression(C=.3, max_iter=300))
        model.fit(transform.transform(x), labels(training), sample_weight=fit_weights)
        def logits(batch):
            return model.decision_function(transform.transform(_matrix(batch, family))).reshape(-1, 1)
        calibrator = LogisticRegression(C=.3, max_iter=300)
        calibrator.fit(logits(tuning), labels(tuning), sample_weight=calibration_weights)
        predictions[family] = calibrator.predict_proba(logits(assessment))[:, 1]

    groups = defaultdict(list)
    for i, (sample, _) in enumerate(assessment):
        for group in ("all", sample.side, band(sample.ask)):
            groups[group].append(i)
        if sample.ask < .10:
            groups["strictly_below_10c"].append(i)
        emit({"ticker": sample.market, "side": sample.side, "decision_at": sample.opened + sample.t,
              "horizon_s": horizon, "probabilities": {name: float(values[i]) for name, values in predictions.items()}})

    report = {}
    for name, indices in groups.items():
        matched = [assessment[i] for i in indices]
        resolved = [i for i in indices if _known(assessment[i][0])]
        outcomes = [assessment[i][0] for i in resolved]
        report[name] = {
            "resolved": len(resolved), "unresolved": len(indices) - len(resolved),
            "markets": len({s.market for s, _ in matched}),
            "variants": {
                variant: {**warning_metrics(matched, values[indices]),
                          "brier": float(np.mean((values[resolved] - [_target(s) for s in outcomes]) ** 2))
                          if resolved else None}
                for variant, values in predictions.items()
            },
        }
        if name in ("all", "strictly_below_10c"):
            for variant, values in predictions.items():
                bins = []
                for low, high in ((0, .2), (.2, .5), (.5, CUT), (CUT, 1.01)):
                    members = [i for i in resolved if low <= values[i] < high]
                    bins.append({"low": low, "high": min(high, 1.), "n": len(members),
                                 "mean_probability": float(values[members].mean()) if members else None,
                                 "observed_rate": float(np.mean([_target(assessment[i][0]) for i in members]))
                                 if members else None})
                report[name]["variants"][variant]["calibration_bins"] = bins
            report[name]["paired_brier_delta"] = {
                f"{new}_minus_{old}": _loss_delta([assessment[i] for i in resolved], predictions[new][resolved],
                                                 predictions[old][resolved], 90235 + horizon)
                for new, old in PRIMARY
            }
    return {"status": "MATCHED_RESEARCH_REPLAY", "groups": report}


def protocol_sha256():
    return sha256(_json_bytes(closure((Path(__file__).stem,)))).hexdigest()


def load_context(root, digest, plan, phase, spec):
    start, end = plan.spans[phase]
    manifest = json.loads(_pinned(root / "manifest.json", digest, 128 * 1024))
    if (manifest.get("schema") != SCHEMA or manifest.get("phase") != phase
            or manifest.get("registry_sha256") != plan.digest or manifest.get("span") != [start, end]
            or manifest.get("model_sha256") != spec["btc_model_sha256"]
            or manifest.get("rule_document_sha256") != spec["rule_document_sha256"]):
        raise ValueError("market context provenance does not match registry")
    _pinned(root / "rule.txt", spec["rule_document_sha256"], 512 * 1024)
    rules = {}
    for raw in json.loads(_pinned(root / "markets.json", manifest["markets_sha256"], MAX_BYTES)):
        item = Rule(**raw)
        if (item.ticker in rules or item.rule_sha256 != spec["rule_document_sha256"]
                or item.official_index != spec["official_index"] or not start + 900 <= item.close <= end):
            raise ValueError("invalid, conflicting or unregistered market terms")
        rules[item.ticker] = item
    blob = _pinned(root / "context.jsonl", manifest["context_sha256"], MAX_BYTES)
    context = {}
    for line in blob.splitlines():
        raw = json.loads(line)
        raw["reference"] = Tick(**raw["reference"])
        raw["average"] = tuple(Tick(**tick) for tick in raw["average"])
        raw["volatility"] = tuple(Tick(**tick) for tick in raw["volatility"])
        row = Context(**raw)
        key = row.ticker, row.at
        if (key in context or row.ticker not in rules or not _num(row.at)
                or not rules[row.ticker].close - 900 <= row.at < rules[row.ticker].close):
            raise ValueError("duplicate or out-of-scope BTC context")
        context[key] = row
    if len(context) != manifest["context_rows"] or not 0 < len(context) <= MAX_ROWS:
        raise ValueError("unexpected number of BTC context rows")
    return rules, context


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("registry", "predictions", *PHASES, *(f"{phase}-context" for phase in PHASES)):
        parser.add_argument("--" + name, type=Path, required=True)
        if name != "predictions":
            parser.add_argument("--" + name + "-sha256", required=True)
    args = parser.parse_args()
    try:
        preflight()
        plan = registry(args.registry, args.registry_sha256)
        guard_cohort(plan)
        spec = pinned_json(args.registry, plan.digest)["kalshi_bridge_90235"]
        if (spec["protocol_sha256"] != protocol_sha256()
                or any(lo < NEW_RECORDING_START for lo, hi in plan.spans.values())
                or not _num(spec["btc_frozen_at"]) or spec["btc_frozen_at"] >= plan.spans["fit"][0]
                or plan.frozen >= plan.spans["fit"][0] or utc_now() < plan.spans["prospective"][1]):
            raise ValueError("bridge requires a separately preregistered, matured dataset and frozen BTC model")
        if args.predictions.exists():
            raise FileExistsError("refusing to replace an existing forecast replay")
        if any(not isinstance(spec.get(k), str) or len(spec[k]) != 64
               or any(c not in "0123456789abcdef" for c in spec[k])
               for k in ("btc_model_sha256", "rule_document_sha256")):
            raise ValueError("invalid source digests")

        batches = {h: [] for h in HORIZONS}
        coverage = {}
        sources = {}
        for phase in PHASES:
            root, pin = getattr(args, phase), getattr(args, phase + "_sha256")
            context_pin = getattr(args, phase + "_context_sha256")
            sources[phase] = {"quotes": pin, "context": context_pin}
            capture = pinned_json(root / "manifest.json", pin)
            if (capture.get("quote_clock") != "actual_local_receipt"
                    or not 0 < capture["files"]["kalshi.jsonl.gz"]["bytes"] <= 256 * 1024 * 1024
                    or not 0 < capture["kalshi_quote_rows"] <= 400_000):
                raise ValueError("bridge requires bounded, receipt-clock Kalshi quotes")
            rules, context = load_context(getattr(args, phase + "_context"), context_pin, plan, phase, spec)
            matched = {h: [] for h in HORIZONS}
            counts = {h: Counter() for h in HORIZONS}
            considered = 0
            for market in phase_quotes(root, pin, plan, phase):
                rule = rules.get(market["ticker"])
                decision_context = {}
                for horizon in HORIZONS:
                    for sample in rows(market, horizon):
                        key = sample.side, sample.t
                        if key not in decision_context:
                            ctx = context.get((sample.market, sample.opened + sample.t))
                            decision_context[key] = attach(sample, ctx, rule) if rule is not None else (None, "missing_terms")
                        values, reason = decision_context[key]
                        count = counts[horizon]
                        count[reason] += 1
                        count["considered"] += 1
                        considered += 1
                        if considered > MAX_ROWS:
                            raise ValueError("phase replay exceeds decision budget")
                        if values is not None:
                            future = sample.future if phase == "prospective" else ()
                            matched[horizon].append((replace(sample, future=future, exit_tail=()), values))
            coverage[phase] = counts
            for horizon in HORIZONS:
                batches[horizon].append(matched[horizon])

        replay = bytearray()
        def emit(row):
            replay.extend(_json_bytes({**row, "registry_sha256": plan.digest, "scope": "RESEARCH_REPLAY",
                                       "target": "future_confirmed_executable_bid_reversal"}).rstrip() + b"\n")
            if len(replay) > MAX_BYTES:
                raise ValueError("forecast replay exceeds disk budget")

        report = {h: evaluate(*batches[h], h, emit) for h in HORIZONS}
        if replay:
            _new_file(args.predictions, replay)
        print(_json_bytes({"study": SCHEMA, "coverage": coverage, "results": report, "source_manifests": sources,
                           "prediction_sha256": sha256(replay).hexdigest() if replay else None,
                           "economic_status": "NO_OBSERVED_DELIVERY_OR_EXECUTION"}).decode())
    except (OSError, TypeError, ValueError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
