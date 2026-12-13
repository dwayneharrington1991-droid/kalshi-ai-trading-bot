"""Off-box development benchmark for independently forecast executable prices and genuine advance warnings."""
from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
import hashlib
import json
import os
import tempfile
from pathlib import Path

import numpy as np

from registry_fingerprints import closure
from research_contract_price import epoch
from research_engine_c_streamed import preflight
from research_master_coordination import guard_cohort
from research_road90 import phase_quotes
from research_road90_btc_context import load_phase as load_spot_phase
from research_road90_reversal_events import (
    CONFIRM_S, HORIZONS, LOOKBACK_S, NEW_RECORDING_START, continuous_points, reversals,
)
from research_scalp import SIDES, exit_net, fee
from research_scalp_execution_audit import ARRIVAL_WINDOW, DELAYS, MAX_AGE
from research_sledgehammer_cohort import pinned_json, registry, utc_now

PRICE_HORIZONS = (120, 180, 210, 240, 270, 300)
WINDOWS = (10, 15, 20, 30, 60, 90, 120)
BAND_EDGES = (.001, .005, .01, .03, .05, .10, .20, .35, .45, .65, .70, 1.)
BAND_NAMES = ("0.1c or less", "0.1–0.5c", "0.5–1c", "1–3c", "3–5c", "5–10c", "10–20c",
              "20–35c", "35–45c", "45–65c", "65–70c", "above 70c")
MIN_MARKETS, MIN_CLASS_MARKETS = 24, 5
WARN_THRESHOLD = .70
GRID = 5
MAX_ROWS = 150_000
MAX_PREDICTION_BYTES = 128 * 1024 * 1024
# The registered decision target remains the 40th peak quantile. Other quantiles
# describe uncertainty and are scored independently, never used to pick the target.
QUANTILES = (.10, .25, .40, .60, .75, .90)
TARGET_INDEX = QUANTILES.index(.40)
UPPER_INDEX = QUANTILES.index(.75)


@dataclass(frozen=True)
class Sample:
    market: str
    opened: float
    side: str
    segment: int
    t: int
    horizon: int
    ask: float
    bid: float
    features: tuple
    future: tuple
    event: float | None
    developing: bool
    reversal_known: bool
    fee_multiplier: float
    prior_rebound: bool = False
    exit_tail: tuple = ()
    btc_context: tuple | None = None

    @property
    def peak(self):
        return max((p.bid for p in self.future), default=None)


def band(ask):
    return BAND_NAMES[bisect_left(BAND_EDGES, ask)]


def rows(market, horizon):
    opened, closed = (epoch(market[k]) for k in ("opens_at", "closes_at"))
    if closed - opened != 900 or horizon not in set(HORIZONS + PRICE_HORIZONS):
        raise ValueError("unsupported horizon or market duration")
    tape = market["rows"]
    if any(b["t"] <= a["t"] for a, b in zip(tape, tape[1:])):
        raise ValueError("unordered or duplicate quote snapshots")
    for side in SIDES:
        for segment_id, segment in enumerate(continuous_points(tape, side)):
            times = [p.observed for p in segment]
            events = reversals(segment) if horizon in HORIZONS else []
            first = max(LOOKBACK_S, int((times[0] + LOOKBACK_S + GRID - 1) // GRID) * GRID)
            last = min(899 - horizon, int(times[-1] + MAX_AGE))
            for t in range(first, last + 1, GRID):
                history = segment[bisect_right(times, t - LOOKBACK_S) - 1:bisect_right(times, t)]
                if len(history) < 3 or t - history[-1].received > MAX_AGE:
                    continue
                current = history[-1]
                short = segment[bisect_right(times, t - 10) - 1]
                bids = [p.bid for p in history]
                book = (current.bid, current.ask, current.ask - current.bid, (900 - t) / 900,
                        float(np.log1p(current.depth)), float(np.log1p(current.ask_depth)))
                micro = (current.bid - short.bid, current.bid - history[0].bid,
                         max(bids) - current.bid, current.bid - min(bids),
                         float(np.abs(np.diff(bids)).sum()), float(np.log1p(current.depth) - np.log1p(short.depth)),
                         float(np.log1p(current.ask_depth) - np.log1p(short.ask_depth)))
                recent_low = min((p for p in history if p.observed >= t - CONFIRM_S), key=lambda p: p.bid)
                earlier_peak = max((p.bid for p in history if p.observed < recent_low.observed), default=recent_low.bid)
                prior_rebound = (earlier_peak - recent_low.bid >= min(.02, max(.001, .25 * earlier_peak)) - 1e-9
                                 and current.bid - recent_low.bid >= .001 - 1e-9
                                 and current.observed > recent_low.observed)
                next_event = next((e for e in events if t < e.onset <= t + horizon), None)
                developing = any(e.onset <= t < e.confirmed + 15 for e in events)
                # Keep missing horizons in the denominator, and never substitute settlement.
                future = tuple(segment[bisect_right(times, t):bisect_right(times, t + horizon)])
                if not (future and times[-1] >= t + horizon and future[-1].observed >= t + horizon - MAX_AGE):
                    future = ()
                exit_tail = tuple(segment[bisect_right(times, t + horizon):
                                          bisect_right(times, min(899.999999, t + horizon + max(DELAYS) + ARRIVAL_WINDOW))])
                yield Sample(market["ticker"], opened, side, segment_id, t, horizon, current.ask, current.bid,
                             (*book, *micro), future, next_event.onset if next_event else None, developing,
                             next_event is not None or times[-1] >= t + horizon + CONFIRM_S,
                             market["fee_multiplier"], prior_rebound, exit_tail)


def _markets(data):
    return {row.market for row in data}


def _separate(*phases):
    for previous, following in zip(phases, phases[1:]):
        if (not previous or not following or _markets(previous) & _markets(following)
                or max(p.opened + 900 for p in previous) >= min(p.opened for p in following)):
            raise ValueError("requires disjoint chronological markets and completed prior markets")
    if len(phases) == 3 and _markets(phases[0]) & _markets(phases[-1]):
        raise ValueError("assessment reuses fit markets")


def _matrix(data, family):
    if family == "book_plus_spot":
        return np.asarray([(*row.features, *row.btc_context) for row in data])
    return np.asarray([row.features if family == "book_precursors" else row.features[:6] for row in data])


def _weights(data):
    counts = Counter(p.market for p in data)
    scale = len(data) / len(counts)
    return np.array([scale / counts[row.market] for row in data])


def _binary(x, data, labels):
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    if min(len({p.market for p, got in zip(data, labels) if got == label}) for label in (0, 1)) < MIN_CLASS_MARKETS:
        return None
    model = make_pipeline(StandardScaler(), LogisticRegression(C=.3, random_state=0))
    return model.fit(x, labels, logisticregression__sample_weight=_weights(data))


def _cal_prob(model, data):
    return [None] * len(data) if model is None else model.predict_proba(data)[:, 1].tolist()


def _paired_mae(rows, forecasts, base, *, observed=lambda p: p.peak):
    groups = defaultdict(list)
    for p, pred, baseline in zip(rows, forecasts, base):
        truth = observed(p)
        if truth is not None:
            groups[p.market].append(abs(pred - truth) - abs(baseline - truth))
    diff = np.array([np.mean(group) for _, group in sorted(groups.items())])
    if not len(diff):
        return {"markets": 0, "difference": None, "ci95": None, "p_value": None}
    observed = float(diff.mean())
    rng = np.random.default_rng(90222)
    selected = rng.choice(diff, size=(1000, len(diff)), replace=True).mean(axis=1)
    signs = rng.choice((-1, 1), size=(1000, len(diff)))
    p_value = float((1 + np.sum(np.abs((signs * diff).mean(axis=1)) >= abs(observed))) / 1001)
    return {"markets": len(diff), "difference": observed, "ci95": np.quantile(selected, [.025, .975]).tolist(),
            "p_value": p_value}


def _entry_exit(row, target, delay):
    entry_time = row.t + delay
    if row.ask > .70:
        return "entry_above_cap", None
    if not row.future:
        return "unobserved", None
    for entry in row.future:
        if entry.received < entry_time:
            continue
        if entry.observed > entry_time + ARRIVAL_WINDOW:
            return "entry_unobserved", None
        if entry.ask > row.ask:
            return "verified_miss", 0.
        break
    else:
        return "entry_unobserved", None
    for quote in row.future:
        if quote.received > entry.received and quote.bid >= target:
            exit_time = quote.observed + delay
            for exit_quote in (*row.future, *row.exit_tail):
                if exit_quote.received >= exit_time and exit_quote.observed <= exit_time + ARRIVAL_WINDOW:
                    net = exit_net(exit_quote.bid, entry.ask, row.fee_multiplier)
                    return ("target_executed" if exit_quote.bid >= target else "target_lost_to_delay"), net
            return "exit_unobserved", None
    exit_time = row.t + row.horizon + delay
    for quote in row.exit_tail:
        if quote.received >= exit_time and quote.observed <= exit_time + ARRIVAL_WINDOW:
            return "target_not_seen", exit_net(quote.bid, entry.ask, row.fee_multiplier)
    return "deadline_exit_unobserved", None


def _price_report(data, prices, probabilities, intervals=None):
    groups = defaultdict(list)
    for i, p in enumerate(data):
        groups["all"].append(i)
        groups[p.side].append(i)
        groups[band(p.ask)].append(i)
        for window in WINDOWS:
            if 900 - p.t <= window:
                groups[f"final_{window}s"].append(i)
    output = {}
    for key, indices in groups.items():
        observed = [i for i in indices if data[i].peak is not None]
        picked = [i for i in observed if prices[i] > data[i].ask + 1e-9]
        calibrated = [i for i in picked if probabilities[i] is not None]
        def hit(i):
            return int(data[i].peak >= prices[i])
        economics = {}
        proposed = [i for i in indices if prices[i] > data[i].ask + 1e-9]
        allowed = [i for i in proposed if data[i].ask <= .70]
        for delay in DELAYS:
            replay = [_entry_exit(data[i], prices[i], delay) for i in allowed]
            gains = [net for _, net in replay if net is not None]
            unresolved_bound = [-data[i].ask - fee(data[i].ask, 1, data[i].fee_multiplier) - .01
                                for i, (_, net) in zip(allowed, replay) if net is None]
            economics[delay] = {"statuses": dict(Counter(s for s, _ in replay)), "known_net_count": len(gains),
                                "conditional_observed_net": float(np.mean(gains)) if gains else None,
                                "average_win": float(np.mean([x for x in gains if x > 0])) if any(x > 0 for x in gains) else None,
                                "average_loss": float(np.mean([x for x in gains if x < 0])) if any(x < 0 for x in gains) else None,
                                "conservative_net_per_proposed_entry": (
                                    sum(gains + unresolved_bound) / len(replay) if replay else None)}
        output[key] = {"opportunities": len(indices), "unknown": len(indices) - len(observed),
                       "price_forecasts_above_entry_cap": len(proposed) - len(allowed),
                       "hypothetical_entry_opportunities": len(allowed),
                       "above_ask_observed": len(picked), "target_hits": sum(hit(i) for i in picked),
                       "brier": float(np.mean([(probabilities[i] - hit(i)) ** 2 for i in calibrated])) if calibrated else None,
                       "probability_sample": len(calibrated), "manual_replay": economics,
                       "band_observed_coverage": (float(np.mean([prices[i] <= data[i].peak <= intervals[i] for i in observed]))
                                                  if intervals is not None and observed else None)}
    return output


def _warning_report(assessment, probabilities):
    eligible_events = {(r.market, r.side, r.segment, r.event) for r in assessment if r.event is not None}
    seen, chosen, leads = set(), set(), []
    counts = Counter()
    usable, observed_entries = Counter(), Counter()
    for r, p in zip(assessment, probabilities):
        if r.prior_rebound or p is None or p < WARN_THRESHOLD:
            continue
        on = (r.market, r.side, r.segment, r.event)
        per = r.market, r.side, r.t
        if per in chosen:
            continue
        chosen.add(per)
        if r.developing:
            counts["already_developing"] += 1
        elif r.event is None:
            counts["false_warning" if r.reversal_known else "unknown"] += 1
        elif on in seen:
            counts["duplicate_event"] += 1
        else:
            seen.add(on)
            counts["distinct_advance_warning"] += 1
            lead = r.event - r.t
            leads.append(lead)
            for delay in DELAYS:
                arrival = r.t + 2 + delay
                usable[delay] += arrival < r.event
                observed_entries[delay] += any(arrival <= q.received <= q.observed < r.event
                                               and q.observed <= arrival + ARRIVAL_WINDOW and q.ask <= r.ask
                                               for q in r.future)
    positives = counts["distinct_advance_warning"]
    errors = counts["false_warning"] + counts["already_developing"]
    return {"counts": dict(counts), "eligible_events": len(eligible_events), "missed_events": len(eligible_events - seen),
            "precision_known_nonduplicate": positives / (positives + errors) if positives + errors else None,
            "recall_observed_events": positives / len(eligible_events) if eligible_events else None,
            "median_lead_s": float(np.median(leads)) if leads else None,
            "usable_at_assumed_2s_delivery": dict(usable), "observed_pre_onset_entries": dict(observed_entries)}


def _peak_quantile_report(assessment, distributions):
    eligible = [(i, p) for i, p in enumerate(assessment) if p.peak is not None]
    result = {}
    for j, q in enumerate(QUANTILES):
        deltas = [p.peak - distributions[j, i] for i, p in eligible]
        result[q] = {"scored": len(deltas), "markets": len({p.market for _, p in eligible}),
                     "fraction_strictly_below": float(np.mean([d < 0 for d in deltas])) if deltas else None,
                     "fraction_at_or_below": float(np.mean([d <= 0 for d in deltas])) if deltas else None,
                     "pinball_loss": float(np.mean([max(q * d, (q - 1) * d) for d in deltas])) if deltas else None}
    return result


def evaluate(fit, calibration, assessment, emit=None, *, include_spot=False):
    from sklearn.ensemble import HistGradientBoostingRegressor

    if not fit or not calibration or not assessment:
        return {"status": "INSUFFICIENT_ELIGIBLE_MARKETS"}
    _separate(fit, calibration, assessment)
    if include_spot and any(row.btc_context is None for phase in (fit, calibration, assessment) for row in phase):
        raise ValueError("spot models require matched, continuously covered rows")
    if len({r.horizon for phase in (fit, calibration, assessment) for r in phase}) != 1:
        raise ValueError("cannot mix forecast horizons")
    for phase in (fit, calibration, assessment):
        if len({(r.market, r.side, r.t) for r in phase}) != len(phase):
            raise ValueError("duplicate forecast decision")
    usable = [r for r in fit if r.peak is not None]
    if len(_markets(usable)) < MIN_MARKETS or len(_markets(calibration)) < MIN_MARKETS // 2:
        return {"status": "INSUFFICIENT_ELIGIBLE_MARKETS"}
    persistence = [r.bid for r in assessment]
    report = {"status": "DEVELOPMENT_ONLY", "assessment_markets": len(_markets(assessment)), "candidates": {},
              "fixed_plus_3c": _price_report(assessment, [min(1., p.ask + .03) for p in assessment],
                                              [None] * len(assessment))}
    quote_target, quote_terminal = None, None
    families = ("quote_only", "book_precursors", "book_plus_spot") if include_spot else ("quote_only", "book_precursors")
    book_target, book_terminal = None, None
    for name in families:
        x_fit, x_assess, weights = _matrix(usable, name), _matrix(assessment, name), _weights(usable)
        def estimator(target, quantile):
            return HistGradientBoostingRegressor(loss="quantile", quantile=quantile, max_iter=70,
                     max_leaf_nodes=12, min_samples_leaf=18, random_state=0).fit(x_fit, target, sample_weight=weights)
        estimators = [estimator([p.peak for p in usable], q) for q in QUANTILES]
        def distribution(matrix):
            return np.sort(np.clip([m.predict(matrix) for m in estimators], 0., 1.), axis=0)
        peak_quantiles = distribution(x_assess)
        lo, upper = peak_quantiles[TARGET_INDEX], peak_quantiles[UPPER_INDEX]
        terminal = lambda row: row.future[-1].bid if row.future else None
        at_horizon = np.clip(estimator([terminal(p) for p in usable], .5).predict(x_assess), 0., 1.)
        baseline_score = _paired_mae(assessment, at_horizon, persistence, observed=terminal)
        incremental = None
        if quote_target is None:
            quote_target, quote_terminal = lo, at_horizon
        else:
            incremental = {"peak": _paired_mae(assessment, lo, quote_target),
                           "terminal": _paired_mae(assessment, at_horizon, quote_terminal, observed=terminal)}
        marginal_spot = None
        if name == "book_precursors":
            book_target, book_terminal = lo, at_horizon
        elif name == "book_plus_spot":
            marginal_spot = {"peak": _paired_mae(assessment, lo, book_target),
                             "terminal": _paired_mae(assessment, at_horizon, book_terminal, observed=terminal)}
        actual = [(p, pred) for p, pred in zip(assessment, at_horizon) if terminal(p) is not None]
        signs = lambda difference: 1 if difference > .0001 else -1 if difference < -.0001 else 0
        terminal_calls = [(signs(terminal(p) - p.bid), signs(pred - p.bid)) for p, pred in actual]
        directional = {"sample": len(terminal_calls), "flat_calls": sum(pred == 0 for _, pred in terminal_calls),
                       "correct_direction": sum(observed == pred and pred != 0 for observed, pred in terminal_calls),
                       "wrong_direction": sum(observed != pred and pred != 0 for observed, pred in terminal_calls),
                       "persistence_correct_flat": sum(observed == 0 for observed, _ in terminal_calls)}
        paired = _paired_mae(assessment, lo, persistence)
        cal_target = distribution(_matrix(calibration, name))[TARGET_INDEX]
        cal_rows = [(p, v) for p, v in zip(calibration, cal_target) if p.peak is not None and v > p.ask]
        hit_features = lambda data: np.asarray([[p.ask, v - p.ask, p.features[2], p.features[3]] for p, v in data])
        target_model = (_binary(hit_features(cal_rows), [p for p, _ in cal_rows],
                                [int(p.peak >= v) for p, v in cal_rows]) if cal_rows else None)
        p_hit = _cal_prob(target_model, hit_features(zip(assessment, lo)))
        target_times = [(p, v, next((q.observed - p.t for q in p.future if q.bid >= v), None))
                        for p, v in cal_rows]
        hit_times = [(p, v, t) for p, v, t in target_times if t is not None]
        predicted_times = None
        if len({p.market for p, _, _ in hit_times}) >= MIN_CLASS_MARKETS:
            from sklearn.linear_model import Ridge
            m = Ridge(alpha=4.).fit(hit_features((p, v) for p, v, _ in hit_times),
                                    [t for _, _, t in hit_times], sample_weight=_weights([p for p, _, _ in hit_times]))
            predicted_times = np.clip(m.predict(hit_features(zip(assessment, lo))), 0., assessment[0].horizon)
        time_errors = []
        if predicted_times is not None:
            for p, target, estimated in zip(assessment, lo, predicted_times):
                if p.peak is None or target <= p.ask:
                    continue
                actual = next((q.observed - p.t for q in p.future if q.bid >= target), None)
                if actual is not None:
                    time_errors.append(abs(actual - estimated))
        warn_fit = [p for p in fit if p.reversal_known and not p.developing]
        warn_model = (_binary(_matrix(warn_fit, name), warn_fit, [int(p.event is not None) for p in warn_fit])
                      if warn_fit else None)
        # Fit the calibration against frozen raw warning scores, never assessment labels.
        warn_cal = [p for p in calibration if p.reversal_known and not p.developing]
        cal_model = (_binary(np.asarray(_cal_prob(warn_model, _matrix(warn_cal, name)))[:, None], warn_cal,
                             [int(p.event is not None) for p in warn_cal]) if warn_model is not None and warn_cal else None)
        p_warn = (_cal_prob(cal_model, np.asarray(_cal_prob(warn_model, _matrix(assessment, name)))[:, None])
                  if cal_model is not None else [None] * len(assessment))
        onset_times = None
        onset_errors = []
        onset_fit = [p for p in warn_cal if p.event is not None]
        if len(_markets(onset_fit)) >= MIN_CLASS_MARKETS:
            from sklearn.linear_model import Ridge
            onset_model = Ridge(alpha=10.).fit(_matrix(onset_fit, name), [p.event - p.t for p in onset_fit],
                                               sample_weight=_weights(onset_fit))
            onset_times = np.clip(onset_model.predict(x_assess), 0., assessment[0].horizon)
            onset_errors = [abs(p.event - p.t - estimate) for p, estimate in zip(assessment, onset_times)
                            if p.event is not None and not p.developing and not p.prior_rebound]
        if emit is not None:
            low_bid = np.clip(estimator([min(q.bid for q in p.future) for p in usable], .20).predict(x_assess), 0., 1.)
            for i, p in enumerate(assessment):
                enough_room = lo[i] > p.ask + 1e-9
                emit({"market": p.market, "side": p.side, "decision_t": p.opened + p.t, "horizon_s": p.horizon,
                      "market_close": p.opened + 900, "best_ask": p.ask,
                      "predicted_terminal_bid": float(at_horizon[i]), "bid_floor_quantile_20": float(low_bid[i]),
                      "forecast_peak_target": float(lo[i]) if enough_room else None,
                      "peak_quantile_75": float(upper[i]),
                      "peak_bid_quantiles": {str(q): float(peak_quantiles[j, i]) for j, q in enumerate(QUANTILES)},
                      "target_hit_estimate": p_hit[i] if enough_room else None,
                      "conditional_seconds_to_target": (float(predicted_times[i])
                                                        if enough_room and predicted_times is not None else None),
                      "anticipatory_probability": None if p.prior_rebound else p_warn[i],
                      "conditional_seconds_to_rebound": (float(onset_times[i]) if onset_times is not None
                                                         and not p.prior_rebound else None),
                      "warning_status": "rebound_already_observed" if p.prior_rebound else "research_candidate",
                      "can_model_entry_at_current_ask": p.ask <= .70,
                      "model": name, "research_only": True, "actionable": False})
        report["candidates"][name] = {"market_cluster_mae_difference_vs_persistence": paired,
                                      "terminal_bid_mae_difference_vs_persistence": baseline_score,
                                      "terminal_direction": directional, "incremental_vs_quote_only": incremental,
                                      "incremental_spot_vs_book": marginal_spot,
                                      "executable_target": _price_report(assessment, lo, p_hit, upper),
                                      "peak_quantile_calibration": _peak_quantile_report(assessment, peak_quantiles),
                                      "conditional_onset_time": {"events": len(onset_errors),
                                                                "mae_seconds": (float(np.mean(onset_errors))
                                                                                if onset_errors else None)},
                                      "target_time": {"conditional_attainment_samples": len(time_errors),
                                                      "mae_seconds": float(np.mean(time_errors)) if time_errors else None},
                                      "warning": _warning_report(assessment, p_warn)}
    return report


def protocol_sha256():
    return hashlib.sha256(json.dumps(closure((Path(__file__).stem,)), sort_keys=True).encode()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", required=True, type=Path)
    parser.add_argument("--registry-sha256", required=True)
    for name in ("fit", "calibration", "assessment"):
        parser.add_argument(f"--{name}", required=True, type=Path)
        parser.add_argument(f"--{name}-sha256", required=True)
        parser.add_argument(f"--{name}-spot", type=Path)
        parser.add_argument(f"--{name}-spot-sha256")
    parser.add_argument("--predictions", type=Path, help="Optional new private JSONL development replay destination.")
    a = parser.parse_args()
    temp = None
    stream = None
    try:
        preflight()
        plan = registry(a.registry, a.registry_sha256)
        guard_cohort(plan)
        spec = pinned_json(a.registry, plan.digest)["dynamic_flip_90222"]
        if spec["protocol_sha256"] != protocol_sha256():
            raise ValueError("dynamic study source does not match registry")
        phases = spec["development_spans"]
        if set(phases) != {"fit", "calibration", "assessment"}:
            raise ValueError("requires three separately registered development packets")
        from research_sledgehammer_cohort import Registry, span
        spans = {k: span(phases[k], market_aligned=True) for k in ("fit", "calibration", "assessment")}
        if (any(lo < NEW_RECORDING_START or not any(a <= lo < hi <= b for a, b in
                                                       (plan.spans["fit"], plan.spans["calibration"]))
                for lo, hi in spans.values()) or list(spans.values()) != sorted(spans.values())
                or any(a1[1] > a2[0] for a1, a2 in zip(spans.values(), list(spans.values())[1:]))
                or not max(plan.frozen, plan.spans["calibration"][1]) <= utc_now() < plan.spans["prospective"][0]):
            raise ValueError("development packets fall outside the elapsed unsealed development period")
        # Check the three subspans directly against every pinned protected interval too.
        subplan = Registry(plan.digest, spans, plan.frozen)
        guard_cohort(subplan)
        requested_spot = {phase: (getattr(a, phase + "_spot"), getattr(a, phase + "_spot_sha256")) for phase in spans}
        use_spot = spec.get("include_receipted_spot") is True
        if (use_spot and not all(x and y for x, y in requested_spot.values())
                or not use_spot and any(x or y for x, y in requested_spot.values())):
            raise ValueError("spot packets disagree with the registered feature policy")
        context = {phase: load_spot_phase(*requested_spot[phase], subplan, phase)
                   for phase in spans} if use_spot else {}
        report = {}
        emit = None
        if a.predictions is not None:
            if a.predictions.exists():
                raise FileExistsError("refusing to overwrite the forecast replay")
            stream = tempfile.NamedTemporaryFile(dir=a.predictions.parent, prefix=".dynamic-flip-", delete=False)
            temp = Path(stream.name)
            def emit(row):
                payload = json.dumps({**row, "registry_sha256": plan.digest, "protocol_sha256": spec["protocol_sha256"]},
                                     allow_nan=False, sort_keys=True).encode() + b"\n"
                if stream.tell() + len(payload) > MAX_PREDICTION_BYTES:
                    raise ValueError("forecast replay exceeds its disk budget")
                stream.write(payload)
        for horizon in HORIZONS + tuple(h for h in PRICE_HORIZONS if h not in HORIZONS):
            batch = []
            for phase in spans:
                packet = phase_quotes(getattr(a, phase), getattr(a, f"{phase}_sha256"), subplan, phase)
                data = []
                for market in packet:
                    data.extend(rows(market, horizon))
                    if len(data) > MAX_ROWS:
                        raise ValueError("bounded development row budget exceeded")
                batch.append(data)
            report[horizon] = evaluate(*batch, emit=emit)
            if use_spot:
                attached = []
                for phase, original in zip(spans, batch):
                    matched = []
                    for row in original:
                        value = context[phase].features(row.opened + row.t, row.side)
                        if value is not None:
                            matched.append(replace(row, btc_context=value))
                    attached.append(matched)
                report[horizon]["matched_spot_coverage"] = {phase: {"received": len(matched), "total": len(original)}
                                                              for phase, matched, original in zip(spans, attached, batch)}
                report[horizon]["matched_spot"] = evaluate(*attached, include_spot=True)
        comparisons = []
        for top in report.values():
            for value in (top, top.get("matched_spot", {})):
                for candidate in value.get("candidates", {}).values():
                    comparisons.extend((candidate["market_cluster_mae_difference_vs_persistence"],
                                        candidate["terminal_bid_mae_difference_vs_persistence"]))
                    comparisons.extend((candidate["incremental_vs_quote_only"] or {}).values())
                    comparisons.extend((candidate["incremental_spot_vs_book"] or {}).values())
        tests = sorted((record for record in comparisons if record["p_value"] is not None),
                       key=lambda record: record["p_value"])
        high = 0.
        for i, record in enumerate(tests):
            high = max(high, min(1., record["p_value"] * (len(tests) - i)))
            record["holm_p_value"] = high
        result = json.dumps(report, allow_nan=False, sort_keys=True)
        if stream is not None:
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            os.link(temp, a.predictions)
        print(result)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    finally:
        if stream is not None and not stream.closed:
            stream.close()
        if temp is not None:
            temp.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
