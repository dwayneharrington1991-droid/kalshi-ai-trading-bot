"""Depth and sequential price-change ablations on a pinned public 4-hour book sample."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import numpy as np

from research_engine_c_streamed import preflight
from research_master_coordination import guard_cohort
from research_road90_phase2_master_runner import _json_bytes, _new_file, _pinned
from research_road90_reversal_events import Point, reversals
from research_sledgehammer_cohort import Registry

BOOK_SHA = "e1e4bfc25a340df44ec4e418e36a12af5547bf51b7d3fe29dc157dfa26da5265"
MARKETS_SHA = "8868f9c46caaf474976e26551ffe322bc6aad744f050f53e2a46e267b0af1f33"
START = 1787097600
MARKET_SECONDS = 14400
HORIZONS = (30, 120, 300)
DELAYS = (3, 5, 10, 15)
MIN_EDGE = .20
MAX_AGE = 5
PIPELINE = 2


def load(folder):
    import pyarrow.parquet as pq

    guard_cohort(Registry(BOOK_SHA, {"single_day_book_diagnostic": (START, START + 86400)}, 0))
    rows = csv.DictReader(_pinned(folder / "markets.csv", MARKETS_SHA, 20_000).decode().splitlines())
    identities = {}
    for row in rows:
        opening = int(row["slug"].removeprefix("btc-updown-4h-"))
        end = int(datetime.fromisoformat(row["end_time"]).timestamp())
        if end - opening != MARKET_SECONDS or opening % MARKET_SECONDS:
            raise ValueError("market interval and slug disagree")
        if START <= opening < START + 86400:
            for side, token in (("UP", row["yes_token_id"]), ("DOWN", row["no_token_id"])):
                identities[row["condition_id"], str(token)] = opening, side
    if len(identities) != 12:
        raise ValueError("expected both sides of six calendar windows")
    columns = ["ts_src_ms", "ts_recv_ns", "condition_id", "token_id", "msg_seq", "bid_ask_reconciles",
               *[f"{side}_{key}_{level}" for side in ("bid", "ask") for key in ("px", "sz") for level in (1, 2, 3)]]
    source = pq.ParquetFile(BytesIO(_pinned(folder / "l2.parquet", BOOK_SHA, 20_000_000)))
    if source.metadata.num_rows != 640735:
        raise ValueError("unexpected published snapshot count")
    grouped = defaultdict(list)
    for batch in source.iter_batches(columns=columns, batch_size=54000):
        table = batch.to_pydict()
        for values in zip(*(table[c] for c in columns), strict=True):
            event, receipt, condition, token, seq, reconciled, *levels = values
            key = identities.get((condition, str(token)))
            if key is None or event is None:
                continue
            opening, _ = key
            event, receipt = event / 1000., receipt / 1e9
            if not 0 <= receipt - event <= 5 or not opening <= receipt < opening + MARKET_SECONDS:
                continue
            bid, ask, bsize, asize = levels[0], levels[6], levels[3], levels[9]
            if (reconciled and None not in (bid, ask, bsize, asize)
                    and 0 < bid < ask < 1 and min(bsize, asize) >= 1):
                bid_depth = sum(size or 0. for size in levels[3:6])
                ask_depth = sum(size or 0. for size in levels[9:12])
                row = (bid, ask, bsize, asize, bid_depth, ask_depth)
            else:
                row = (np.nan,) * 6
            grouped[key].append((receipt - opening, seq, *row))
    return grouped


def grid(events):
    output = np.full((MARKET_SECONDS, 7), np.nan)
    data = np.asarray(sorted(events, key=lambda row: row[:2]))
    if not len(data):
        return output
    seconds = np.arange(MARKET_SECONDS)
    loc = np.searchsorted(data[:, 0], seconds, side="right") - 1
    indices = np.maximum(loc, 0)
    keep = (loc >= 0) & (seconds - data[indices, 0] <= MAX_AGE)
    output[keep, :6] = data[loc[keep], 2:]
    output[keep, 6] = data[loc[keep], 0]
    return output


def cusum(increments, allowance):
    up = down = 0.
    for step in increments:
        up = max(0., up + float(step) - allowance)
        down = max(0., down - float(step) - allowance)
    return up, down


def candidate_rows(grouped):
    result = {h: [] for h in HORIZONS}
    for (market, side), events in sorted(grouped.items()):
        values = grid(events)
        good = np.isfinite(values[:, 0])
        segments = np.where(good, np.cumsum(~good), -1)
        by_segment = {}
        for segment in np.unique(segments[good]):
            seconds = np.flatnonzero(segments == segment)
            by_segment[segment] = reversals([Point(float(t), float(values[t, 6]), *values[t, :4]) for t in seconds])
        for t in range(60, MARKET_SECONDS - 30, 15):
            if not good[t] or segments[t - 45] != segments[t]:
                continue
            hist = values[t - 45:t + 1]
            bid, ask, bsize, asize, bid_depth, ask_depth, _ = hist[-1]
            movement = hist[:, 0]
            deltas = np.diff(movement)
            allowance = max(.0005, float(np.median(np.abs(deltas))))
            up, down = cusum(deltas, allowance)
            features = (
                bid, ask, ask - bid, (MARKET_SECONDS - t) / MARKET_SECONDS, bid - movement[-6],
                bid - movement[-16], bid - movement[0], float(np.std(deltas)), up, down,
                bid - float(movement.min()), float(movement.max()) - bid,
                (bsize - asize) / (bsize + asize), (bid_depth - ask_depth) / (bid_depth + ask_depth),
                np.log1p(bid_depth) - np.log1p(hist[-11, 4]), np.log1p(ask_depth) - np.log1p(hist[-11, 5]),
            )
            events_here = by_segment[segments[t]]
            developing = any(event.onset <= t < event.confirmed + 15 for event in events_here)
            for h in HORIZONS:
                if t + h >= MARKET_SECONDS:
                    continue
                path = values[t:t + h + 1]
                event = next((ev for ev in events_here if t < ev.onset and ev.confirmed <= t + h), None)
                result[h].append((market, side, t, features, path, None if developing else event))
    return result


def replay(path, decision, target, delay):
    arrival = PIPELINE + delay
    seen = path[arrival:min(arrival + 5, len(path))]
    if not len(seen) or not np.isfinite(path[:arrival, 0]).all():
        return "unresolved", None
    fresh = np.flatnonzero(np.isfinite(seen[:, 0]) & (seen[:, 6] >= decision + arrival))
    if not len(fresh):
        return "unresolved", None
    first = int(fresh[0] + arrival)
    if not np.isfinite(path[:first + 1, 0]).all():
        return "unresolved", None
    paid = path[first, 1]
    if paid > path[0, 1] + 1e-9:
        return "entry_repriced", 0.
    for t in range(first + 1, len(path)):
        bid = path[t, 0]
        if not np.isfinite(bid):
            return "unresolved", None
        if not (bid >= target or bid <= paid - .05):
            continue
        if t + delay >= len(path):
            break
        arrival = t + delay
        window = path[arrival:min(arrival + 5, len(path))]
        fresh = np.flatnonzero(np.isfinite(window[:, 0]) & (window[:, 6] >= decision + arrival))
        if not len(fresh):
            return "unresolved", None
        exit_at = int(arrival + fresh[0])
        if not np.isfinite(path[t:exit_at + 1, 0]).all():
            return "unresolved", None
        quote = path[exit_at, 0]
        retained = bid >= target and quote >= target and np.all(path[t:exit_at + 1, 0] > paid - .05)
        return ("target" if retained else "barrier_no_target"), float(quote - paid)
    return ("deadline", float(path[-1, 0] - paid)) if np.isfinite(path[:, 0]).all() else ("unresolved", None)


def price_band(ask):
    for upper, label in ((.001, "at_most_0.1%"), (.01, "0.1–1%"), (.05, "1–5%"),
                         (.10, "5–10%"), (.20, "10–20%"), (.45, "20–45%"), (.70, "45–70%")):
        if ask <= upper:
            return label
    return "above_70%"


def analyze(rows, h):
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    fit_peak = [r for r in rows if r[0] < START + 2 * MARKET_SECONDS and np.isfinite(r[4][:, 0]).all()]
    fit_risk = [r for r in rows if START + 2 * MARKET_SECONDS <= r[0] < START + 3 * MARKET_SECONDS]
    calibration = [r for r in rows if START + 3 * MARKET_SECONDS <= r[0] < START + 4 * MARKET_SECONDS]
    test = [r for r in rows if r[0] >= START + 4 * MARKET_SECONDS]
    report = {"phases_markets": [len({r[0] for r in group}) for group in (fit_peak, fit_risk, calibration, test)],
              "assessment_rows": len(test)}
    if len(fit_peak) < 100 or not all((fit_risk, calibration, test)):
        return {**report, "status": "INSUFFICIENT_QUOTE_PATHS"}
    x = np.array([r[3] for r in fit_peak])
    dx = np.array([r[4][1:, 0].max() - r[3][0] for r in fit_peak])
    model = HistGradientBoostingRegressor(loss="quantile", quantile=.9, max_iter=45, max_leaf_nodes=6,
                                           early_stopping=False, random_state=90274).fit(x, dx)

    def targets(group):
        m = np.array([r[3] for r in group])
        return np.clip(m[:, 0] + model.predict(m), 0., 1.)

    ts = targets(test)
    observed = np.array([np.isfinite(r[4][:, 0]).all() for r in test])
    true = np.array([r[4][1:, 0].max() if ok else np.nan for r, ok in zip(test, observed, strict=True)])
    at = np.array([r[3][0] for r in test])
    report["complete_path_rows"] = int(observed.sum())
    report["peak_mae_fraction"] = {
        "persistence": float(np.abs(at[observed] - true[observed]).mean()),
        "pooled": float(np.abs(np.clip(at + np.quantile(dx, .9), 0, 1)[observed] - true[observed]).mean()),
        "conditional": float(np.abs(ts[observed] - true[observed]).mean()),
    } if observed.any() else {}
    qualified = [(r, t) for r, t in zip(test, ts, strict=True)
                 if t - r[3][1] >= max(MIN_EDGE, r[3][1] * .5) - 1e-9]
    report["high_upside_candidates"] = len(qualified)
    report["all_prices_by_band"] = dict(Counter(price_band(r[3][1]) for r in test))
    report["high_upside_by_price_band"] = dict(Counter(price_band(r[3][1]) for r, _ in qualified))
    report["high_upside_by_side"] = dict(Counter(r[1] for r, _ in qualified))
    report["high_upside_assessment_by_delay"] = {}
    for delay in DELAYS:
        statuses = [replay(r[4], r[2], target, delay) for r, target in qualified]
        resolved = [(status, gross) for status, gross in statuses if gross is not None]
        report["high_upside_assessment_by_delay"][delay] = {
            "counts": dict(Counter(status for status, _ in statuses)),
            "observed_opportunity_net_dollar_sensitivity": {
                cost: float(np.mean([gross - (cost if status != "entry_repriced" else 0.)
                                     for status, gross in resolved])) if resolved else None
                for cost in (0., .01, .02)
            },
        }
    # A separate reversal-only diagnostic isolates precursor discrimination from price-target size.
    def labels(group):
        return np.asarray([r[5] is not None and r[5].onset - r[2] >= 17 for r in group])

    def mask(group):
        return np.asarray([np.isfinite(r[4][:, 0]).all() for r in group])

    known_fit = mask(fit_risk)
    train_y = labels(fit_risk)[known_fit]
    lab = labels(test)
    report["resolved_lead_positive"] = int((lab & observed).sum())
    report["available_reversals_by_delay"] = {
        delay: len({(r[0], r[1], r[5].onset) for r, known in zip(test, observed, strict=True)
                    if known and r[5] is not None and r[5].onset - r[2] >= PIPELINE + delay + 10})
        for delay in DELAYS
    }
    report["precursors"] = {}
    common, calibration_x = (np.array([r[3] for r in g]) for g in (test, calibration))
    fits = np.array([r[3] for r in fit_risk])
    candidates = {"momentum": (common[:, 5], calibration_x[:, 5])}
    if len(set(train_y)) == 2:
        for name, n in (("quote", 8), ("change_point", 12), ("change_point_and_depth", 16)):
            clf = make_pipeline(StandardScaler(), LogisticRegression(C=.2))
            clf.fit(fits[known_fit, :n], train_y)
            candidates[name] = (clf.predict_proba(common[:, :n])[:, 1], clf.predict_proba(calibration_x[:, :n])[:, 1])
    for name, (scores, calibrate) in candidates.items():
        cut = float(np.quantile(calibrate, .95))
        chosen = np.flatnonzero(scores >= cut)
        hits = int((lab[chosen] & observed[chosen]).sum())
        opportunities = {(r[0], r[1], r[5].onset) for r, positive, known in zip(test, lab, observed, strict=True)
                         if positive and known}
        detected = {(test[i][0], test[i][1], test[i][5].onset) for i in chosen if lab[i] and observed[i]}
        lead = [test[i][5].onset - test[i][2] - 7 for i in chosen if lab[i] and observed[i]]
        report["precursors"][name] = {"warning_rows": len(chosen), "covered_markets": len({test[i][0] for i in chosen}),
                                      "coverage_all_rows": len(chosen) / len(test), "success_rows": hits,
                                      "unresolved_rows": int((~observed[chosen]).sum()),
                                      "precision_all": hits / len(chosen) if len(chosen) else None,
                                      "event_recall": len(detected) / len(opportunities) if opportunities else None,
                                      "median_usable_lead_s": float(np.median(lead)) if lead else None}
        if name != "momentum" and observed.any():
            report["precursors"][name]["resolved_brier"] = float(np.mean((scores[observed] - lab[observed])**2))
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--packet", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    preflight()
    if a.out.exists():
        raise FileExistsError(a.out)
    rows = candidate_rows(load(a.packet))
    result = {"scope": "polymarket_four_hour_receipt_clock_single_day_diagnostic",
              "source_sha256": [BOOK_SHA, MARKETS_SHA], "results": {h: analyze(rows[h], h) for h in HORIZONS}}
    raw = _json_bytes(result)
    _new_file(a.out, raw)
    print(sha256(raw).hexdigest())


if __name__ == "__main__":
    main()
