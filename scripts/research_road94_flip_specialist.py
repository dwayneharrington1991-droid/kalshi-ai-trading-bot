"""Matched pre-onset liquidity study on development-only receipt-clock books."""
from __future__ import annotations

import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

import numpy as np

from research_engine_c_streamed import preflight
from research_road90_phase2_master_runner import _json_bytes, _new_file
from research_road90_reversal_events import Point, reversals
from research_road94_book_regimes import BOOK_SHA, MARKETS_SHA, MARKET_SECONDS, START, grid, load, replay
from research_road94_selective import coefficients

LEGACY_END = START + 4 * MARKET_SECONDS
CHECK_START = START + 2 * MARKET_SECONDS
LEADS = (5, 10, 15, 20, 30, 45, 60, 120)
HORIZON = 180
MANUAL = (3, 5, 10, 15)
PROCESSING = 2


@dataclass(frozen=True)
class State:
    market: int
    side: str
    decision: int
    values: tuple
    path: np.ndarray
    onset: float | None
    available: bool
    developing: bool


def band(price):
    for top, label in ((.001, "≤0.1%"), (.01, "0.1–1%"), (.03, "1–3%"), (.05, "3–5%"),
                       (.10, "5–10%"), (.20, "10–20%"), (.30, "20–30%"), (.50, "30–50%"),
                       (.70, "50–70%")):
        if price <= top:
            return label
    return "above 70%"


def liquidity_features(history):
    """Track observed queue changes at unchanged price levels on the causal trailing book."""
    bid, ask, bid_size, ask_size, bid_depth, ask_depth, _ = history.T
    bid_changes, ask_changes = np.diff(bid), np.diff(ask)
    b_still, a_still = bid_changes == 0, ask_changes == 0
    b_flow, a_flow = np.diff(np.log1p(bid_size)), np.diff(np.log1p(ask_size))
    b_flow = b_flow[b_still]
    a_flow = a_flow[a_still]
    return (
        bid[-1], ask[-1], ask[-1] - bid[-1],
        bid[-1] - bid[-6], bid[-1] - bid[-16], bid[-1] - bid[0],
        float(np.std(bid_changes)), float(np.log1p(bid_size[-1] + ask_size[-1])),
        float(np.maximum(b_flow, 0).sum()), float(np.maximum(-b_flow, 0).sum()),
        float(np.maximum(a_flow, 0).sum()), float(np.maximum(-a_flow, 0).sum()),
        (bid_depth[-1] - ask_depth[-1]) / (bid_depth[-1] + ask_depth[-1]),
        float(np.log1p(bid_depth[-1]) - np.log1p(bid_depth[0])),
        float(np.log1p(ask_depth[-1]) - np.log1p(ask_depth[0])),
        float(np.mean(b_still)), float(np.mean(a_still)),
    )


def states(grouped):
    result = []
    for (market, side), tape in sorted(grouped.items()):
        if market >= LEGACY_END:
            raise ValueError("prior assessment markets are outside this development study")
        quotes = grid(tape)
        valid = np.isfinite(quotes[:, 0])
        segments = np.where(valid, np.cumsum(~valid), -1)
        catalog = {}
        for segment in np.unique(segments[valid]):
            seconds = np.flatnonzero(segments == segment)
            points = [Point(float(t), float(quotes[t, 6]), *quotes[t, :4]) for t in seconds]
            catalog[segment] = reversals(points)
        for t in range(45, MARKET_SECONDS - HORIZON, 5):
            serial = segments[t]
            if not valid[t] or serial != segments[t - 45]:
                continue
            events = catalog[serial]
            developing = any(e.onset <= t < e.confirmed + 15 for e in events)
            upcoming = next((e for e in events if t < e.onset and e.confirmed <= t + HORIZON), None)
            result.append(State(market, side, t, liquidity_features(quotes[t-45:t+1]),
                                quotes[t:t+HORIZON+1], upcoming.onset if upcoming else None,
                                bool(serial == segments[t+HORIZON]), developing))
    return result


def pair_events(rows, lead):
    """One pre-onset case per event, one same-market control with fully observed follow-up."""
    controls = defaultdict(list)
    events = {}
    min_raw = lead + PROCESSING + 5
    key = lambda r: (r.market, r.side, band(r.values[1]), r.decision // 1800)
    for row in rows:
        if row.developing:
            continue
        if row.onset is None:
            if row.available:
                controls[key(row)].append(row)
        elif min_raw <= row.onset - row.decision < min_raw + 5:
            identity = row.market, row.side, row.onset
            if identity not in events:
                events[identity] = row
    matches = []
    used = set()
    for row in sorted(events.values(), key=lambda r: (r.market, r.decision, r.side)):
        comparable = [other for other in controls[key(row)] if (other.market, other.side, other.decision) not in used
                      and abs(other.values[2] - row.values[2]) <= .015
                      and abs(other.decision - row.decision) >= HORIZON]
        if comparable:
            peer = min(comparable, key=lambda other: (abs(other.values[1] - row.values[1]),
                                                     abs(other.decision - row.decision)))
            used.add((peer.market, peer.side, peer.decision))
            matches.append((row, peer))
    return matches, len(events)


def features(pairs, count):
    return np.array([np.array(a.values[:count]) - np.array(b.values[:count]) for a, b in pairs])


def matched_rank(train, check, count):
    if len(train) < 25 or not check:
        return None
    difference = features(train, count)
    x = np.vstack((difference, -difference))
    spec = coefficients(x, np.repeat((1, 0), len(difference)))
    if spec is None:
        return None
    delta = ((features(check, count) / spec["scale"]) @ spec["coef"])
    return {"wins": int((delta > 0).sum()), "ties": int((delta == 0).sum()),
            "rank_fraction": float(np.mean((delta > 0) + .5 * (delta == 0)))}


def forecast_peaks(rows):
    from sklearn.ensemble import HistGradientBoostingRegressor

    found = [(r, (r.path[1:, 0].max() - r.values[0])) for r in rows if r.available]
    if len(found) < 100:
        return None
    x = np.array([r.values for r, _ in found])
    y = np.array([v for _, v in found])
    return HistGradientBoostingRegressor(loss="quantile", quantile=.9, max_iter=45, max_leaf_nodes=6,
                                          early_stopping=False, random_state=90282).fit(x, y)


def evaluate(rows):
    fit = [r for r in rows if r.market < CHECK_START]
    check = [r for r in rows if r.market >= CHECK_START]
    target_model = forecast_peaks(fit)
    pooled = {}
    for lead in (10, 15, 20):
        pairs, _ = pair_events(fit, lead)
        for case, control in pairs:
            pooled.setdefault((case.market, case.side, case.onset), (case, control))
    report = {
        "pooled_fit_distinct_events_10_to_20s": len(pooled),
        "fit_markets": len({r.market for r in fit}), "development_check_markets": len({r.market for r in check}),
        "check_decision_rows": len(check), "quote_coverage_rows": sum(r.available for r in check),
        "all_price_bands": dict(Counter(band(r.values[1]) for r in check)), "leads": {},
    }
    for lead in LEADS:
        train, candidates_fit = pair_events(fit, lead)
        matched, available_events = pair_events(check, lead)
        if not matched:
            report["leads"][lead] = {"pre_onset_cases": available_events, "matched_events": 0}
            continue
        prices = features(matched, 8)
        momentum = -prices[:, 4]
        result = {"fit_pre_onset_cases": candidates_fit, "fit_matched_events": len(train),
                  "pre_onset_cases": available_events, "matched_events": len(matched),
                  "matched_markets": len({r.market for r, _ in matched}),
                  "matched_prices_percent": dict(Counter(band(r.values[1]) for r, _ in matched)),
                  "momentum_rank_fraction": float(np.mean((momentum > 0) + .5 * (momentum == 0))),
                  "matched_quote": matched_rank(train, matched, 8),
                  "matched_liquidity": matched_rank(train, matched, len(matched[0][0].values)),
                  "pooled_matched_quote": matched_rank(list(pooled.values()), matched, 8),
                  "pooled_matched_liquidity": matched_rank(list(pooled.values()), matched, len(matched[0][0].values))}
        if target_model is not None:
            features_ = np.array([r.values for r, _ in matched])
            targets = np.clip(features_[:, 0] + target_model.predict(features_), 0., 1.)
            admitted = [(r, target) for (r, _), target in zip(matched, targets, strict=True)
                        if target - r.values[1] >= max(.20, r.values[1] * .5) - 1e-9]
            result["large_dynamic_cases"] = len(admitted)
            result["delay_replay"] = {
                delay: dict(Counter(replay(r.path, r.decision, target, delay)[0] for r, target in admitted))
                for delay in MANUAL
            }
        report["leads"][lead] = result
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--packet", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    args = p.parse_args()
    preflight()
    if args.out.exists():
        raise FileExistsError(args.out)
    source = {key: rows for key, rows in load(args.packet).items() if key[0] < LEGACY_END}
    result = {"scope": "viewed_four_hour_polymarket_development_only_matched_reversal_ranking",
              "source_sha256": [BOOK_SHA, MARKETS_SHA], "results": evaluate(states(source))}
    blob = _json_bytes(result)
    _new_file(args.out, blob)
    print(sha256(blob).hexdigest())


if __name__ == "__main__":
    main()
