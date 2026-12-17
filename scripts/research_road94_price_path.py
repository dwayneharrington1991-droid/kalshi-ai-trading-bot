"""Offline price-path proxy and market-block calibration for pinned July 2026 data."""
from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
from io import BytesIO
import math
from pathlib import Path
from zipfile import ZipFile

import numpy as np

from research_engine_c_streamed import preflight
from research_master_coordination import guard_cohort
from research_road90_phase2_master_runner import _json_bytes, _new_file, _pinned
from research_sledgehammer_cohort import Registry

ARCHIVE = "0d6490ef5df2178cfb5dc93d960aafbd1c0227996666e390815b86c25572ec3d"
BOUNDS = (1783296000, 1783900800, 1784160000, 1784505600)
HORIZONS = (5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 240, 300)
QUANTILES = (.1, .6, .9)
FRESH_SECONDS = 5
ALPHA = .20
TARGET_HORIZONS = (60, 120, 180, 240, 300)
REACTION_DELAYS = (3, 5, 10, 15)
DURATION = 900


def archive_tables(path):
    import pyarrow.parquet as pq

    guard_cohort(Registry(ARCHIVE, {"july_proxy": (BOUNDS[0], BOUNDS[-1])}, 0))
    raw = _pinned(path, ARCHIVE, 10_000_000)
    with ZipFile(BytesIO(raw)) as archive:
        for name in ("top", "trades"):
            info = archive.getinfo(f"btc_15m__{name}.parquet")
            if info.file_size > 6_000_000:
                raise ValueError("archive member too large")
            table = pq.ParquetFile(BytesIO(archive.read(info)))
            if table.metadata.num_rows > 2_000_000:
                raise ValueError("archive row limit")
            yield table.read().to_pydict()


def group_feed(columns, flow=False):
    grouped = defaultdict(list)
    fields = (("window_start", "up", "ts", "ts_recv", "sz", "buy") if flow else
              ("window_start", "up", "ts", "bid", "ask"))
    for opening, side, timestamp, *values in zip(*(columns[name] for name in fields), strict=True):
        if opening % DURATION or not BOUNDS[0] <= opening < BOUNDS[-1] or type(side) is not bool:
            raise ValueError("unexpected market bucket or side")
        t = (timestamp - opening * 1000) / 1000
        if flow:
            receipt, size, buy = values
            if receipt is None or size is None or size <= 0 or type(buy) is not bool:
                continue
            receipt = (receipt - opening * 1000) / 1000
            if not 0 <= receipt - t <= 30 or not 0 <= t <= receipt < DURATION:
                continue
            entry = (receipt, size / 1_000_000 * (1 if buy else -1))
        else:
            bid, ask = values
            if not 0 <= t < DURATION:
                continue
            if bid is None or ask is None or not 0 < bid < ask < 1000:
                entry = (t, np.nan, np.nan)
            else:
                entry = (t, bid / 1000, ask / 1000)
        grouped[opening, side].append(entry)
    return grouped


def quote_grid(events):
    seconds = np.arange(DURATION)
    # Conflicting observations at the same archive timestamp have no usable ordering.
    by_time = {}
    for t, bid, ask in events:
        if t in by_time and by_time[t] != (bid, ask):
            by_time[t] = (np.nan, np.nan)
        else:
            by_time[t] = (bid, ask)
    if not by_time:
        return np.full((DURATION, 2), np.nan)
    stamps = np.array(sorted(by_time))
    pairs = np.array([by_time[t] for t in stamps])
    offsets = np.searchsorted(stamps, seconds, side="right") - 1
    inside = (offsets >= 0) & (seconds - stamps[np.maximum(offsets, 0)] <= FRESH_SECONDS)
    grid = np.full((DURATION, 2), np.nan)
    grid[inside] = pairs[offsets[inside]]
    return grid


def features(grid, trades):
    cumulative = np.zeros((DURATION + 1, 3))
    for receipt, signed in trades:
        first_visible = math.ceil(receipt)
        if first_visible < DURATION:
            cumulative[first_visible + 1] += (signed, abs(signed), 1)
    cumulative = np.cumsum(cumulative, axis=0)
    for t in range(30, DURATION - min(HORIZONS), 15):
        window = grid[t - 30:t + 1, 0]
        if not np.isfinite(grid[t]).all() or not np.isfinite(window[0]):
            continue
        if np.isfinite(window).sum() < 24:
            continue
        bid, ask = grid[t]
        summaries = (bid, ask, ask - bid, (DURATION - t) / DURATION, bid - window[0],
                     bid - np.nanmin(window), np.nanmax(window) - bid, np.nanstd(window))
        flow = []
        for length in (10, 30):
            signed, size, count = cumulative[t + 1] - cumulative[t - length + 1]
            flow.extend((signed / size if size else 0., np.log1p(size), np.log1p(count)))
        yield t, (*summaries, *flow)


def samples(quotes, trades):
    result = {h: [] for h in HORIZONS}
    for key, events in sorted(quotes.items()):
        opening, _ = key
        grid = quote_grid(events)
        for t, values in features(grid, trades.get(key, ())):
            for h in HORIZONS:
                if t + h >= DURATION:
                    continue
                path = grid[t + 1:t + h + 1, 0]
                if np.isfinite(path).all():
                    peak, minimum = path.max(), path.min()
                else:
                    peak = minimum = np.nan
                result[h].append((opening, values, (peak, path[-1], minimum), t, key[1],
                                  grid[t:t + h + 1] if h in TARGET_HORIZONS else None))
    return result


def block_radius(scores, markets, alpha=ALPHA):
    """Finite-rank calibration for simultaneous observed paths in an entire market."""
    groups = defaultdict(list)
    for score, market in zip(scores, markets, strict=True):
        groups[market].append(score)
    if not 0 < alpha < 1 or not groups or not np.isfinite(scores).all():
        raise ValueError("invalid calibration input")
    maxima = sorted(max(0., max(group)) for group in groups.values())
    rank = math.ceil((len(maxima) + 1) * (1 - alpha))
    return maxima[rank - 1] if rank <= len(maxima) else None


def interval_report(y, low, high, markets):
    covered = (low <= y) & (y <= high)
    groups = defaultdict(list)
    for market, hit in zip(markets, covered, strict=True):
        groups[market].append(hit)
    return {
        "row_coverage": float(covered.mean()), "market_coverage": float(np.mean([all(g) for g in groups.values()])),
        "mean_width": float(np.mean(high - low)),
    }


def proxy_first_passage(path, target, delay):
    """Event-clock screening diagnostic. A carried quote is not a modeled fill."""
    arrival = 2 + delay
    ask = path[0, 1]
    observed = path[arrival:, 1]
    if not observed.size or not np.isfinite(observed[0]):
        return "entry_unobserved", None
    if observed[0] > ask:
        return "entry_repriced", None
    paid = observed[0]
    for t in range(arrival + 1, len(path)):
        bid = path[t, 0]
        if not np.isfinite(bid):
            return "path_unobserved", None
        if bid <= paid - .05 + 1e-9:
            return "downside_first", None
        if bid >= target:
            exit_at = t + delay
            if exit_at >= len(path) or not np.isfinite(path[t:exit_at + 1, 0]).all():
                return "exit_unobserved", None
            if path[exit_at, 0] < target:
                return "target_decayed", None
            return "target_retained", exit_at
    return "neither_barrier", None


def opportunity_report(rows, test_indices, prices):
    from collections import Counter

    candidates = {}
    for index, target in zip(test_indices, prices, strict=True):
        opening, features, _, decision_at, side, path = rows[index]
        ask = features[1]
        if ask > .70 or target - ask < max(.20, .50 * ask) - 1e-9:
            continue
        previous = candidates.get(opening)
        if previous is None or (decision_at, side) < previous[:2]:
            candidates[opening] = (decision_at, side, path, target)
    report = {}
    for delay in REACTION_DELAYS:
        outcomes = [proxy_first_passage(path, target, delay) for _, _, path, target in candidates.values()]
        counts = Counter(status for status, _ in outcomes)
        times = [seconds for _, seconds in outcomes if seconds is not None]
        report[delay] = {"selected_markets": len(candidates), "counts": dict(counts),
                         "target_time_median_sec": float(np.median(times)) if times else None}
    return report


def evaluate(rows, horizon):
    from sklearn.ensemble import HistGradientBoostingRegressor

    market = np.array([r[0] for r in rows])
    x = np.array([r[1] for r in rows])
    outcomes = np.array([r[2] for r in rows])
    result = {}
    for j, name in enumerate(("peak", "terminal", "minimum")):
        y = outcomes[:, j]
        known = np.isfinite(y)
        fit = known & (market < BOUNDS[1])
        calibration = known & (market >= BOUNDS[1]) & (market < BOUNDS[2])
        test = known & (market >= BOUNDS[2])
        opportunities = (market >= BOUNDS[2]) & (j == 0) & (horizon in TARGET_HORIZONS)
        counts = [int(np.unique(market[mask]).size) for mask in (fit, calibration, test)]
        support = {"fit_cal_assessment_markets": counts, "observed_assessment_rows": int(test.sum()),
                   "all_assessment_rows": int((market >= BOUNDS[2]).sum())}
        report = result[name] = {**support}
        if min(counts) < 12 or fit.sum() < 100:
            report["status"] = "insufficient_support"
            continue
        anchor = x[:, 0]
        residual = y - anchor
        report["persistence_mae"] = float(np.mean(np.abs(residual[test])))
        eval_mask = calibration | test | opportunities
        is_calibration, is_test = calibration[eval_mask], test[eval_mask]
        weights = np.unique(market[fit], return_inverse=True, return_counts=True)
        per_market = 1 / weights[2][weights[1]]
        for family, columns in (("pooled", 0), ("quote", 8), ("quote_trade", x.shape[1])):
            if columns:
                fitted = []
                for q in QUANTILES:
                    model = HistGradientBoostingRegressor(
                        loss="quantile", quantile=q, max_iter=35, max_leaf_nodes=7,
                        min_samples_leaf=45, l2_regularization=.1, early_stopping=False, random_state=90254,
                    )
                    model.fit(x[fit, :columns], residual[fit], sample_weight=per_market / per_market.mean())
                    fitted.append(model.predict(x[eval_mask, :columns]))
                offsets = np.sort(np.column_stack(fitted), axis=1)
            else:
                offsets = np.quantile(residual[fit], QUANTILES)
            prediction = np.clip(anchor[eval_mask, None] + offsets, 0., 1.)
            lc, _, hc = prediction[is_calibration].T
            low, point, high = prediction[is_test].T
            radius = block_radius(np.maximum(lc - y[calibration], y[calibration] - hc), market[calibration])
            report[family] = {
                "q60_mae": float(np.mean(np.abs(point - y[test]))),
                "raw_interval": interval_report(y[test], low, high, market[test]),
                "market_radius": radius,
                "calibrated_interval": None if radius is None else interval_report(
                    y[test], np.maximum(low - radius, 0), np.minimum(high + radius, 1), market[test]),
            }
            if opportunities.any():
                report[family]["large_move_quote_proxy"] = opportunity_report(
                    rows, np.flatnonzero(opportunities), prediction[opportunities[eval_mask], 1])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    preflight()
    if args.out.exists():
        raise FileExistsError(args.out)
    quotes, trades = archive_tables(args.archive)
    quote_groups, trade_groups = group_feed(quotes), group_feed(trades, flow=True)
    del quotes, trades
    data = samples(quote_groups, trade_groups)
    payload = {"schema": "road94-july-price-proxy/1", "archive_sha256": ARCHIVE, "bounds": BOUNDS,
               "scope": "polymarket_event_clock_price_proxy_only",
               "market_counts": [len({key[0] for key in quote_groups if lo <= key[0] < hi})
                                 for lo, hi in zip(BOUNDS, BOUNDS[1:])],
               "results": {h: evaluate(data[h], h) for h in HORIZONS}}
    raw = _json_bytes(payload)
    _new_file(args.out, raw)
    print(hashlib.sha256(raw).hexdigest())


if __name__ == "__main__":
    main()
