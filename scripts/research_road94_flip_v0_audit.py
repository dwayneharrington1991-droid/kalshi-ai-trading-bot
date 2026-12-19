"""Published FLIP V0 arithmetic and a separate two-sided book transfer test."""
from __future__ import annotations

import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path

import numpy as np

from research_engine_c_streamed import preflight
from research_road90_flip_research import COOLDOWN_S, HORIZONS, FlipRule
from research_road90_phase2_master_runner import _json_bytes, _new_file
from research_road94_book_regimes import grid, load, replay
from research_road94_flip_specialist import CHECK_START, HORIZON, LEGACY_END, MANUAL, band, forecast_peaks, liquidity_features, states

PUBLISHED = {10: (1184, .551), 15: (1331, .634), 20: (1338, .691)}
RESOLVED = 1593


def published_arithmetic():
    return {h: {"correct_fades": correct, "resolved": RESOLVED, "precision": correct / RESOLVED,
                "random_time_fade_rate": control, "difference": correct / RESOLVED - control}
            for h, (correct, control) in PUBLISHED.items()}


def v0_signals(books):
    rule = FlipRule()
    last = {}
    keys = {k[0] for k in books}
    for market in sorted(keys):
        if not all((market, side) in books for side in ("UP", "DOWN")):
            continue
        up = books[market, "UP"]
        down = books[market, "DOWN"]
        for t in range(45, len(up) - HORIZON):
            if not np.isfinite(up[t, 1]) or not np.isfinite(down[t, 1]):
                # The next quote must build its own valid trailing history.
                rule.hist.pop(str(market), None)
                continue
            result = rule.update(str(market), t, up[t, 1], down[t, 1])
            if not result or result["abstain"]:
                continue
            away = "UP" if result["away_from"] == "yes" else "DOWN"
            key = market, away
            if t < last.get(key, -COOLDOWN_S) + COOLDOWN_S:
                continue
            last[key] = t
            yield market, away, t


def two_sided_outcome(away, opposite, horizon):
    """Pair the old ask fade with an observed opposite-side bid relative to its own ask."""
    a = away[:horizon + 1]
    b = opposite[:horizon + 1]
    fade = bool(a[1:, 1].min() <= a[0, 1] - .02 + 1e-9) if np.isfinite(a[:, 1]).all() else None
    appreciation = bool(b[1:, 0].max() >= b[0, 1] + .02 - 1e-9) if np.isfinite(b[:, :2]).all() else None
    return fade, appreciation


def transfer(source):
    train = states({key: events for key, events in source.items() if key[0] < CHECK_START})
    model = forecast_peaks(train)
    books = {key: grid(events) for key, events in source.items() if CHECK_START <= key[0] < LEGACY_END}
    breakdown = {h: Counter() for h in HORIZONS}
    markets = set()
    by_price = Counter()
    dynamic = []
    dynamic_unavailable = 0
    for market, away, t in v0_signals(books):
        markets.add(market)
        own = books[market, away]
        other = books[market, "DOWN" if away == "UP" else "UP"]
        by_price[band(other[t, 1])] += 1
        for h in HORIZONS:
            fade, rise = two_sided_outcome(own[t:t+h+1], other[t:t+h+1], h)
            state = ("unresolved" if fade is None or rise is None else
                     "both" if fade and rise else "fade_only" if fade else "opposite_bid_only" if rise else "neither")
            breakdown[h][state] += 1
        past = other[t-45:t+1]
        if model is None or not np.isfinite(past[:, 0]).all():
            dynamic_unavailable += 1
            continue
        target = float(np.clip(other[t, 0] + model.predict([liquidity_features(past)])[0], 0, 1))
        # A positive hurdle after the published cost assumption allows lower absolute moves.
        if target - other[t, 1] > .02:
            dynamic.append((other[t:t+HORIZON+1], t, target))
    cost = {}
    for delay in MANUAL:
        replayed = [replay(path, t, target, delay) for path, t, target in dynamic]
        priced = [(s, n) for s, n in replayed if n is not None]
        cost[delay] = {"disposition": dict(Counter(s for s, _ in replayed)), "priced": len(priced),
                       "mean_net_dollars_at_assumed_2_percent_points_round_trip":
                       float(np.mean([n - (.02 if s != "entry_repriced" else 0.) for s, n in priced])) if priced else None}
    return {"covered_markets": len(markets), "opposite_ask_bands_percent": dict(by_price),
            "same_ask_fade_vs_opposite_bid_appreciation": {h: dict(v) for h, v in breakdown.items()},
            "dynamic_180s_cases_above_cost_hurdle": len(dynamic), "dynamic_price_path_unavailable": dynamic_unavailable,
            "dynamic_delay_and_cost_diagnostic": cost}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--packet", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    a = p.parse_args()
    preflight()
    if a.out.exists():
        raise FileExistsError(a.out)
    raw = _json_bytes({"scope": "published_v0_arithmetic_and_separate_polymarket_development_proxy",
                       "published_v0": published_arithmetic(),
                       "two_book_transfer": transfer({k: v for k, v in load(a.packet).items() if k[0] < LEGACY_END})})
    _new_file(a.out, raw)
    print(sha256(raw).hexdigest())


if __name__ == "__main__":
    main()
