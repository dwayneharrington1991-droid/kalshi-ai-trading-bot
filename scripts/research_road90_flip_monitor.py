"""Anticipatory FLIP research inference separated from developing-move diagnostics."""
from __future__ import annotations

from bisect import bisect_right
from pathlib import Path

import numpy as np

from research_road90_monitor_artifact import (
    Head, book_prefix, context_vector, freeze_head, load_head, market_clock, quote_record, result,
)
from research_road90_reversal_detector import developing
from research_road90_reversal_events import (
    CONFIRM_S, COOLDOWN_S, HORIZONS, LOOKBACK_S, continuous_points, price_band, reversals,
)
from research_lower_price_scalps import asof_quote
from research_scalp_execution_audit import ARRIVAL_WINDOW, MAX_AGE


FEATURES = ("bid", "spread", "log_bid_size", "remaining_fraction", "bid_momentum", "past_peak_minus_bid",
            "past_low_minus_bid", "absolute_bid_changes", "depth_change")
CONTEXT = ("neural_reversal_probability", "momentum_exhaustion", "failed_breakout", "absorption",
           "wall_depletion", "covered_executed_pressure", "covered_cvd_divergence", "cross_exchange_lead",
           "independent_fair_value_delta", "volatility_expansion")


def freeze(settings, fit_rows, calibration_rows, independent_rows, evidence_sha256, *, augmented=False):
    if settings.get("family") != "flip":
        raise ValueError("FLIP requires a FLIP artifact")
    return freeze_head(settings, FEATURES + (CONTEXT if augmented else ()),
                       fit_rows, calibration_rows, independent_rows, evidence_sha256)


def load(path: Path, expected_digest, *, augmented=False):
    return load_head(path, expected_digest, "flip", FEATURES + (CONTEXT if augmented else ()))


def _seen_rebound(points, times, t):
    """Causal conservative guard for the early portion of the benchmark event."""
    if any(event.confirmed + COOLDOWN_S > t for event in reversals(points)):
        return True
    # A short prefix may already show the beginning of a rebound, even before
    # the full 2 cent confirmation required by the independent benchmark.
    recent = points[bisect_right(times, t - CONFIRM_S):]
    if not recent:
        return False
    low = min(recent, key=lambda q: q.bid)
    if low.observed == recent[-1].observed or recent[-1].bid - low.bid < .001 - 1e-9:
        return False
    past = points[bisect_right(times, low.observed - LOOKBACK_S):bisect_right(times, low.observed) - 1]
    if len(past) < 3:
        return False
    peak = max(q.bid for q in past)
    threshold = min(.02, max(.001, .25 * peak))
    return peak - low.bid >= threshold - 1e-9


def assess(market_ticker, side, opened_at, close_t, decision_at, rows,
           heads: dict[int, Head], *, context=None):
    """Return one record for every approved horizon, including explicit abstentions."""
    if not market_clock(market_ticker, side, opened_at, close_t, decision_at):
        return [result("FLIP_WARNING", market_ticker, side, decision_at, close_t, h,
                       reason="INVALID_MARKET_CLOCK") for h in HORIZONS]
    cut = decision_at - opened_at
    remaining = close_t - decision_at
    prefix = book_prefix(rows, cut)
    times = [row["t"] for row in prefix or ()]
    quote = asof_quote(prefix, times, side, cut) if prefix else None
    if quote is None:
        return [result("FLIP_WARNING", market_ticker, side, decision_at, close_t, h,
                       reason="STALE_OR_INVALID_BOOK") for h in HORIZONS]
    quote = quote_record(quote, side, opened_at)
    segments = continuous_points(prefix, side)
    points = segments[-1] if segments else []
    point_times = [p.observed for p in points]
    prior_i = bisect_right(point_times, cut - LOOKBACK_S) - 1
    recent = points[prior_i:] if prior_i >= 0 else []
    values = None
    developing_seen = False
    if recent and cut - recent[-1].received <= MAX_AGE and len(recent) >= 3:
        current = recent[-1]
        values = (current.bid, current.ask - current.bid, float(np.log1p(current.depth)), remaining / 900,
                  current.bid - recent[0].bid, max(q.bid for q in recent) - current.bid,
                  min(q.bid for q in recent) - current.bid,
                  sum(abs(b.bid - a.bid) for a, b in zip(recent, recent[1:])),
                  current.depth - recent[0].depth)
        samples = {"times": [p.received for p in points], "ask": [p.ask for p in points],
                   "depth": [p.ask_depth for p in points]}
        developing_seen = (developing(samples, cut, 900., 900, side)["fired"]
                           or _seen_rebound(points, point_times, cut))
    out = []
    for horizon in HORIZONS:
        head = heads.get(horizon)
        forecast = result("FLIP_WARNING", market_ticker, side, decision_at, close_t,
                          horizon, head=head, quote=quote)
        forecast.update(warning_type=None, price_band=price_band(quote["ask"]),
                        final_120=remaining <= 120, final_60=remaining <= 60, predicted_future_bid=None,
                        estimated_seconds=None)
        if developing_seen:
            forecast.update(warning_type="developing", abstention_reason="MOVE_ALREADY_OBSERVED")
        elif values is None:
            forecast["abstention_reason"] = "INSUFFICIENT_CONTINUOUS_HISTORY"
        elif remaining <= horizon + max(CONFIRM_S, 15 + ARRIVAL_WINDOW):
            forecast["abstention_reason"] = "INSUFFICIENT_HORIZON_BEFORE_CLOSE"
        elif not head or not head.qualified or head.evaluated_through >= opened_at:
            forecast["abstention_reason"] = "NO_QUALIFIED_PINNED_HEAD"
        elif (head.settings["family"] != "flip" or head.settings["horizon_s"] != horizon
              or head.features not in (FEATURES, FEATURES + CONTEXT)):
            forecast["abstention_reason"] = "WRONG_HEAD"
        else:
            vector = values
            if head.features == FEATURES + CONTEXT:
                extra = context_vector(context, market_ticker, side, decision_at, CONTEXT)
                vector = (*values, *extra) if extra is not None else None
            if vector is None:
                forecast["abstention_reason"] = "MISSING_CAUSAL_CONTEXT"
            else:
                probability = head.predict(vector)
                if probability is None:
                    forecast["abstention_reason"] = "OUT_OF_DISTRIBUTION"
                elif probability < head.settings["threshold"]:
                    forecast["abstention_reason"] = "BELOW_WARN_THRESHOLD"
                else:
                    forecast.update(eligible=True, warning_type="anticipatory", probability=probability)
        out.append(forecast)
    return out
