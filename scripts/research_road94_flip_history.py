"""Checkpointed offline PR #46 quote replay and PR #49 specialist fitting."""
from __future__ import annotations

import argparse
from bisect import bisect_left
from collections import defaultdict
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3

import numpy as np

from export_road94_kalshi_recordings import FLIP_90301
from registry_fingerprints import closure
from research_engine_c_streamed import preflight
from research_road90_phase2_master_runner import _json_bytes, _new_file, _num, _pinned
from research_road94_flip_appreciation import TARGET, classify_appreciation, economic_target
from research_road90_official_settlement import iso_epoch
from research_road94_dynamic_horizon import PRICE_BANDS, PRICE_EDGES
from research_road94_flip_intelligence import FAMILIES, MIN_CLASS_MARKETS, causal_features, fit_family, in_scope, raw_scores
from research_road94_flip_roster import ENTRY_REACTION, with_lead
from research_road94_recorded_labels import FEATURE_NAMES
from research_road90_worker_budget import set_memory_limit, worker_slot
from research_road94_selective import (MANUAL, MIN_DAYS, MIN_MARKETS, Row, brier_diagnostics, first_warnings, fit_diagnostics,
                                      metrics, score_diagnostics)
from research_road94_selective_kalshi import (HORIZONS, cases, load_phase, protocol_sha256 as target_protocol,
                                             target_for, target_model)
from research_sledgehammer_cohort import registry, span, utc_now
from research_xex import cluster_ci

SCHEMA = "road94-flip-history/2"
DIRECT_MODE = "direct_quote_fit"
SCORE_CUTS = (.80, .85, .90, .94)
V0_ABLATION = "two_book_without_v0_threshold"
MAX_FIT_ROWS = 150_000
MAX_MARKET_QUOTES = 100_000


def protocol_sha256():
    return sha256(_json_bytes(closure((Path(__file__).stem,)))).hexdigest()


def open_cache(path, binding):
    db = sqlite3.connect(path)
    try:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS binding (id INTEGER PRIMARY KEY CHECK (id=1), value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS markets (opened REAL PRIMARY KEY, ticker TEXT NOT NULL UNIQUE, sampled INTEGER);
            CREATE TABLE IF NOT EXISTS decisions (opened REAL, side TEXT, t INTEGER, vector TEXT, outcomes TEXT,
                bid REAL, peak REAL, ask REAL NOT NULL,
                PRIMARY KEY (opened, side, t), FOREIGN KEY (opened) REFERENCES markets(opened));
        """)
        encoded = _json_bytes(binding).decode()
        with db:
            db.execute("INSERT OR IGNORE INTO binding VALUES (1, ?)", (encoded,))
            if db.execute("SELECT value FROM binding WHERE id=1").fetchone() != (encoded,):
                raise ValueError("checkpoint belongs to different inputs, phase or protocol")
        return db
    except BaseException:
        db.close()
        raise


def replay_market(market, horizon, peak, slippage):
    if len(market["rows"]) > MAX_MARKET_QUOTES:
        raise ValueError("market quote limit exceeded")
    candidates = cases((market,)).get(horizon, ())
    rows = []
    for sample, tape, times in candidates:
        target = target_for(sample, peak)
        if not economic_target(sample.ask, target, sample.fee_multiplier, slippage):
            continue
        vector = causal_features(sample, tape, times, target)
        outcomes = [pre_onset_outcome(sample, tape, times, target, d, slippage) for d in MANUAL]
        rows.append((sample.opened, sample.side, sample.t, json.dumps(vector, allow_nan=False),
                     json.dumps([list((r.target, r.labels, r.adverse, r.eta, r.net, r.lead)) for r in outcomes],
                                allow_nan=False), sample.bid, sample.peak, sample.ask))
    return bool(candidates), rows


def pre_onset_outcome(sample, tape, times, target, delay, slippage):
    row = classify_appreciation(sample, tape, times, target, delay, slippage)
    if sample.prior_rebound:
        # This marker comes from the decision-time prefix. In contrast,
        # sample.developing can depend on a later reversal confirmation.
        entry, touch, _, retained = row.labels
        return replace(row, labels=(entry, touch, 0, retained), lead=None)
    return row


def checkpoint(db, markets, horizon, peak, slippage):
    from research_contract_price import epoch

    for market in markets:
        opened, ticker = epoch(market["opens_at"]), market["ticker"]
        previous = db.execute("SELECT ticker FROM markets WHERE opened=?", (opened,)).fetchone()
        if previous is not None:
            if previous != (ticker,):
                raise ValueError("checkpoint market identity changed")
            continue
        sampled, rows = replay_market(market, horizon, peak, slippage)
        with db:
            db.execute("INSERT INTO markets VALUES (?, ?, ?)", (opened, ticker, sampled))
            db.executemany("INSERT INTO decisions VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)


def read_rows(db, *, minimum=None, maximum=MAX_FIT_ROWS):
    sql = """SELECT d.opened, m.ticker, d.side, d.t, d.vector, d.outcomes, d.ask FROM decisions d
             JOIN markets m USING (opened) WHERE d.opened>=? ORDER BY d.opened, d.t, d.side"""
    for i, (opened, ticker, side, t, features, raw, ask) in enumerate(db.execute(sql, (minimum or 0,)), 1):
        if i > maximum:
            raise ValueError("decision cap exceeded; register a smaller cohort")
        vector = json.loads(features)
        if vector is not None and (len(vector) != len(FEATURE_NAMES) or not all(_num(x) for x in vector)):
            raise ValueError("invalid checkpoint feature schema")
        outcomes = json.loads(raw)
        if len(outcomes) != len(MANUAL):
            raise ValueError("invalid checkpoint delay schema")
        yield vector, [Row(ticker, opened, t, side, tuple(vector) if vector is not None else (ask,),
                           value[0], tuple(value[1]), *value[2:])
                       for value in outcomes]


def fit_rows(db, minimum=None):
    index = MANUAL.index(ENTRY_REACTION)
    return [(outcomes[index], vector) for vector, outcomes in read_rows(db, minimum=minimum) if vector is not None]


def fit_models(fit, calibration):
    result = {}
    for name, width in FAMILIES.items():
        data = [[(row, vector) for row, vector in phase if in_scope(name, vector)] for phase in (fit, calibration)]
        if model := fit_family(*data, width):
            result[name] = model
    return result


def phase_support(db, minimum=None):
    primary = MANUAL.index(ENTRY_REACTION)
    admitted = missing = 0
    families = {name: {"positive": set(), "negative": set(), "unresolved_rows": 0} for name in FAMILIES}
    for vector, outcomes in read_rows(db, minimum=minimum):
        admitted += 1
        if vector is None:
            missing += 1
            continue
        row = outcomes[primary]
        for name, counts in families.items():
            if not in_scope(name, vector):
                continue
            if row.usable is None:
                counts["unresolved_rows"] += 1
            else:
                counts["positive" if row.usable else "negative"].add(row.market)
    return {"economic_rows": admitted, "missing_feature_rows": missing,
            "families": {name: {"positive_markets": len(cell["positive"]), "negative_markets": len(cell["negative"]),
                                "unresolved_rows": cell["unresolved_rows"]} for name, cell in families.items()}}


def fit_direct_peak(markets, horizon, boundary):
    """Reuse PR #46's price estimator on the early fit partition alone."""
    sampled = set()

    def known_paths():
        count = 0
        for market in markets:
            if iso_epoch(market["closes_at"]) > boundary:
                continue
            if len(market["rows"]) > MAX_MARKET_QUOTES:
                raise ValueError("market quote limit exceeded")
            for sample, _, _ in cases((market,)).get(horizon, ()):
                if sample.peak is None:
                    continue
                count += 1
                if count > MAX_FIT_ROWS:
                    raise ValueError("peak fit exceeds decision cap; register a smaller window")
                sampled.add(sample.market)
                yield sample, None, None

    peak = target_model(known_paths())
    if peak is None or len(sampled) < 6:
        raise ValueError("insufficient observed peak paths across early fit markets")
    return peak


def probability(vector, name, model):
    if vector is None or not in_scope(name, vector):
        return None
    width = 11 if name == V0_ABLATION else FAMILIES[name]
    raw = float(raw_scores(np.asarray(vector[:width]), model))
    cal = model["calibrator"]
    return float(np.interp(raw, cal["raw"], cal["probability"])) if cal["raw"][0] <= raw <= cal["raw"][-1] else None


def price_band(row):
    return PRICE_BANDS[bisect_left(PRICE_EDGES, row.features[0])]


def operating_points(rows, scores, comparisons, *, include_price_bands=False):
    available = [(row, score) for row, score in zip(rows, scores, strict=True) if score is not None]
    output = {}
    by_price = defaultdict(list)
    if include_price_bands:
        for row in rows:
            by_price[price_band(row)].append(row)
    for cut in SCORE_CUTS:
        warnings = first_warnings([r for r, _ in available], [p for _, p in available], cut)
        result = metrics(rows, warnings, .05 / comparisons)
        days = defaultdict(lambda: [0, 0])
        for warning in warnings:
            day = days[int(warning.opened) // 86400]
            day[0] += int(warning.usable == 1)
            day[1] += 1
        day_interval = cluster_ci(dict(sorted(days.items())))
        result["utc_day_block_precision_ci95_diagnostic"] = day_interval
        bounds_available = len(warnings) >= MIN_MARKETS and len(days) >= MIN_DAYS and day_interval is not None
        result["precision_goal_diagnostics"] = {
            f"{goal:.2f}": (min(result["one_sided_lower_diagnostic"], day_interval[0]) >= goal
                             if bounds_available else None) for goal in SCORE_CUTS}
        result["false_warning_rate_all_warnings"] = (result["wrong_or_late_warnings"] / len(warnings)
                                                      if warnings else None)
        if include_price_bands:
            result["price_bands"] = {band: metrics(group, [r for r in warnings if price_band(r) == band],
                                                   .05 / (comparisons * len(PRICE_BANDS)))
                                     for band, group in sorted(by_price.items())}
        output[f"{cut:.2f}"] = result
    return output


def matched_brier(rows, entries, names):
    common = [(r, v[2]) for r, v in zip(rows, entries, strict=True) if all(v[2][name] is not None for name in names)]
    return {name: brier_diagnostics([r for r, _ in common], np.asarray([p[name] for _, p in common]))
            for name in names} if common else {}


def assess(db, models, diagnostics=None):
    # Keep the numerical assessment bounded explicitly too. Market replay
    # writes each completed market to disk, independently of this row limit.
    entries = [(vector, outcomes, {name: probability(vector, name, model) for name, model in models.items()})
               for vector, outcomes in read_rows(db)]
    report = {}
    for i, delay in enumerate(MANUAL):
        rows = [v[1][i] for v in entries]
        if not rows:
            report[str(delay)] = {"status": "no_economic_opportunities"}
            continue
        cases_by_lead = {}
        for lead in (10, 15, 20):
            cohort = [with_lead(row, lead) for row in rows]
            lanes = {}
            for name in models:
                scores = [v[2][name] for v in entries]
                comparisons = (len(FAMILIES) + 1) * len(MANUAL) * 3 * len(SCORE_CUTS)
                cutoffs = operating_points(cohort, scores, comparisons, include_price_bands=delay == ENTRY_REACTION)
                lanes[name] = {"predictable_rows": sum(s is not None for s in scores),
                               "metrics": cutoffs["0.94"], "score_cutoffs": cutoffs}
            cases_by_lead[str(lead)] = lanes
        baseline = ("quote_momentum", "two_book_spike")
        report[str(delay)] = {"leads": cases_by_lead, "eligible_rows": len(rows),
                              "matched_brier": matched_brier(rows, entries, tuple(models))
                              if models and delay == ENTRY_REACTION else {},
                              "v0_threshold_ablation_matched_brier": matched_brier(rows, entries, (*baseline, V0_ABLATION))
                              if delay == ENTRY_REACTION and all(k in models for k in (*baseline, V0_ABLATION)) else {}}
    price = db.execute("""SELECT COUNT(*), COUNT(peak), COUNT(DISTINCT CASE WHEN peak IS NOT NULL THEN opened END),
                         AVG(ABS(peak-bid)), AVG(ABS(peak-json_extract(outcomes, '$[0][0]')))
                         FROM decisions""").fetchone()
    primary = MANUAL.index(ENTRY_REACTION)
    timed = [outcomes[primary] for vector, outcomes, _ in entries if vector is not None]
    timing_report = score_diagnostics(timed, "book_direct", diagnostics) if timed and diagnostics else {}
    price_rows = defaultdict(lambda: {"decisions": 0, "missing_features": 0})
    for vector, outcomes, _ in entries:
        row = outcomes[primary]
        key = price_band(row)
        cell = price_rows[key]
        cell["decisions"] += 1
        cell["missing_features"] += int(vector is None)
    return {"execution": report, "conditional_timing_and_downside": timing_report, "entry_price_coverage": dict(price_rows),
            "peak_budget": {"eligible_rows": price[0], "observed_rows": price[1],
            "observed_markets": price[2], "bid_persistence_mae": price[3], "dynamic_target_mae": price[4]}}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("freeze", "assess"))
    for field in ("config", "target-freeze", "model"):
        p.add_argument("--"+field, type=Path, required=field == "config")
        p.add_argument("--"+field+"-sha256", required=field == "config")
    p.add_argument("--checkpoint-dir", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    preflight()
    if a.out.exists():
        raise FileExistsError(a.out)
    config = json.loads(_pinned(a.config, a.config_sha256, 128_000))
    if config.get("schema") != "road94-selective-packet/1":
        raise ValueError("verified PR #46 descriptor required")
    path = Path(config["registry"])
    plan = registry(path, config["registry_sha256"])
    spec = json.loads(_pinned(path, plan.digest, 128_000))["road94_flip_history"]
    now = utc_now()
    cal_end, pros_start = plan.spans["calibration"][1], plan.spans["prospective"][0]
    protocol = protocol_sha256()
    slippage, horizon = spec["slippage_fraction_per_fill"], spec["horizon_s"]
    if (spec["protocol_sha256"] != protocol or spec["target"] != TARGET or horizon not in HORIZONS
            or spec.get("score_cutoffs") != list(SCORE_CUTS)
            or not _num(slippage) or not 0 <= slippage <= .05):
        raise ValueError("invalid historical replay registration")
    development = {s: {k: v for k, v in config["packets"][s].items() if k.endswith("_sha256")}
                   for s in ("fit", "calibration")}
    artifact = None
    if a.mode == "freeze" and not cal_end <= now < pros_start:
        raise ValueError("training must finish before prospective opening")
    if a.mode == "assess":
        if now < plan.spans["prospective"][1] or a.model is None or a.model_sha256 is None:
            raise ValueError("assessment requires a pre-window model and matured prospective cohort")
        artifact = json.loads(_pinned(a.model, a.model_sha256, 5_000_000))
    source = spec.get("target_source", "pr46_freeze")
    boundary = None
    if source == DIRECT_MODE:
        if a.target_freeze is not None or a.target_freeze_sha256 is not None:
            raise ValueError("direct quote mode does not accept an external target freeze")
        excluded_from, excluded_to = span(FLIP_90301)
        if any(start < excluded_to and excluded_from < end for start, end in plan.spans.values()):
            raise ValueError("90301 FLIP study is reserved for its original protocol")
        boundary = iso_epoch(spec["peak_fit_end"])
        if not plan.spans["fit"][0] < boundary < plan.spans["fit"][1] or boundary % 900:
            raise ValueError("peak fit boundary must be a quarter-hour inside fit")
        peak = (artifact["peak_model"] if artifact is not None else
                fit_direct_peak(load_phase(config, plan, "fit", now), horizon, boundary))
    elif source == "pr46_freeze":
        if a.target_freeze is None or a.target_freeze_sha256 is None:
            raise ValueError("registered PR #46 target freeze and digest are required")
        frozen = json.loads(_pinned(a.target_freeze, a.target_freeze_sha256, 5_000_000))
        if (frozen.get("schema") != "road94-selective-freeze/1" or frozen.get("registry_sha256") != plan.digest
                or frozen.get("protocol_sha256") != target_protocol() or frozen.get("packets") != development
                or not cal_end <= frozen["frozen_at"] < pros_start or frozen["frozen_at"] > now):
            raise ValueError("target freeze does not match development packet and registered clocks")
        peak = frozen["models"].get(str(horizon), {}).get("peak_model")
        if peak is None:
            raise ValueError("PR #46 produced no peak artifact; use a new registered direct quote cohort")
    else:
        raise ValueError("unregistered target source")
    peak_digest = sha256(_json_bytes(peak)).hexdigest()
    binding = {"config": a.config_sha256, "protocol": protocol, "target_freeze": a.target_freeze_sha256,
               "registry": plan.digest, "horizon": horizon, "features": list(FEATURE_NAMES), "score_cutoffs": list(SCORE_CUTS),
               "target_source": source, "peak_fit_end": boundary, "peak_sha256": peak_digest, "development": development}

    def prepare(phase):
        cache = a.checkpoint_dir / (phase+".sqlite")
        markets = load_phase(config, plan, phase, now)
        with closing(open_cache(cache, dict(binding, phase=phase))) as db:
            checkpoint(db, markets, horizon, peak, slippage)
        return cache

    if a.mode == "freeze":
        a.checkpoint_dir.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(prepare("fit"))) as fit:
            opens = [r[0] for r in fit.execute("SELECT opened FROM markets WHERE sampled ORDER BY opened")]
            if len(opens) < 12:
                raise ValueError("insufficient fit markets")
            minimum = boundary if boundary is not None else opens[len(opens)//2]
            training = fit_rows(fit, minimum=minimum)
            fit_support = phase_support(fit, minimum=minimum)
        with closing(sqlite3.connect(prepare("calibration"))) as cal:
            calibration = fit_rows(cal)
            cal_support = phase_support(cal)
        models = fit_models(training, calibration)
        ablation = fit_family(training, calibration, 11) if "two_book_spike" in models else None
        training_rows = [row for row, _ in training]
        diagnostics = fit_diagnostics(training_rows, "book_direct") if training_rows else {}
        if len({row.market for row in training_rows if row.eta is not None}) < MIN_CLASS_MARKETS:
            diagnostics.pop("timing", None)
        if any(len({row.market for row in training_rows if row.adverse == value}) < MIN_CLASS_MARKETS for value in (0, 1)):
            diagnostics.pop("downside", None)
        finished = utc_now()
        if finished >= pros_start:
            raise ValueError("training finished after prospective opening")
        report = dict(binding, schema=SCHEMA, artifact="frozen_specialists", frozen_at=finished, families=models,
                      peak_model=peak, horizon_s=horizon, slippage=slippage, diagnostics=diagnostics, v0_ablation=ablation,
                      unfitted_families=sorted(set(FAMILIES)-models.keys()),
                      fit_rows=len(training), calibration_rows=len(calibration),
                      phase_support={"fit": fit_support, "calibration": cal_support})
    else:
        if (artifact.get("schema") != SCHEMA or artifact.get("artifact") != "frozen_specialists"
                or any(artifact.get(k) != v for k, v in binding.items() if k != "config")
                or artifact.get("peak_model") != peak or artifact.get("horizon_s") != horizon
                or artifact.get("slippage") != slippage or not cal_end <= artifact["frozen_at"] < pros_start):
            raise ValueError("incompatible or late model freeze")
        a.checkpoint_dir.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(prepare("prospective"))) as db:
            models = dict(artifact["families"])
            if artifact["v0_ablation"] is not None:
                models[V0_ABLATION] = artifact["v0_ablation"]
            result = assess(db, models, artifact["diagnostics"])
        report = dict(binding, schema=SCHEMA, artifact="historical_assessment", model_sha256=a.model_sha256,
                      scope="REPLAY_ONLY_NO_MEASURED_LIVE_DELIVERY_OR_FILLS", results=result)
    raw = _json_bytes(report)
    _new_file(a.out, raw)
    print(sha256(raw).hexdigest())


if __name__ == "__main__":
    if os.environ.get("SLEDGEHAMMER_OFFBOX_WORKER") != "1" or Path("/home/opc/dual-ai-alerts").exists():
        raise SystemExit("run only on the acknowledged off-box research worker")
    with worker_slot() as acquired:
        if not acquired:
            raise SystemExit("another off-box research job owns the shared worker slot")
        set_memory_limit(os.environ.get("ROAD90_FLIP_MEMORY_MIB", "1536"))
        main()
