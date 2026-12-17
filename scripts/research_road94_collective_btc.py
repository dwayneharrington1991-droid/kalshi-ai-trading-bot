"""Historical BTC spot cross-venue ablations on pinned archives, with no receipt-clock claims."""
from __future__ import annotations

import argparse
import csv
import hashlib
from pathlib import Path

import numpy as np

from research_engine_c_streamed import preflight
from research_master_coordination import guard_cohort
from research_road90_phase2_master_runner import _json_bytes, _new_file, _pinned
from research_road94_price_path import block_radius, interval_report
from research_sledgehammer_cohort import Registry

BINANCE_SHA = "0db5589bf793891bfdf6630bae377790971a8d00b03ff1b64d2cf4fd503fa137"
BITSTAMP_SHA = "d3a20645ae9d23a6fe41ad4864ce7a4088f1c713affa12b4c4bb8958b88900c9"
START, CAL, TEST, END = 1794355200, 1794528000, 1794614400, 1794787200
HORIZONS = (5, 10, 15, 20)
LATENCIES = (1, 3, 5)
STAGES = (300, 60, 30, 15, 10)
SCALES = ("constant", "causal_volatility")


def intake(binance, bitstamp):
    from io import BytesIO
    import pyarrow.parquet as pq

    guard_cohort(Registry(BINANCE_SHA, {"spot_proxy": (START, END)}, 0))
    table = pq.read_table(BytesIO(_pinned(binance, BINANCE_SHA, 12_000_000)),
                          columns=["ts_sec", "close", "volume", "buy_vol"])
    ts, close, volume, buy = (table[k].to_numpy() for k in table.column_names)
    if (not np.array_equal(ts, np.arange(START, END)) or not np.isfinite([close, volume, buy]).all()
            or (close <= 0).any() or (volume < 0).any() or (buy < 0).any()
            or (buy - volume > 1e-8).any()):
        raise ValueError("wrong Binance chronology, prices or volume values")
    text = _pinned(bitstamp, BITSTAMP_SHA, 70_000_000).decode()
    rows = [[float(row[k]) for k in ("timestamp", "close", "volume")] for row in csv.DictReader(text.splitlines())
            if START <= int(row["timestamp"]) < END]
    stamps, prices, sizes = np.asarray(rows).T
    if (not np.isfinite([stamps, prices, sizes]).all() or (np.diff(stamps) <= 0).any()
            or (stamps % 60).any() or (prices <= 0).any() or (sizes < 0).any()):
        raise ValueError("invalid Bitstamp rows in the bound span")
    return (close, volume, buy), (stamps.astype(int), prices, sizes)


def asof_minute(stamps, decisions, extra_delay):
    """A timestamp denotes the start of the minute. Visibility follows its close."""
    return np.searchsorted(stamps + 60 + extra_delay, decisions, side="right") - 1


def traits(t, binance, bitstamp, delay):
    close, volume, buy = binance
    stamps, prices, sizes = bitstamp
    i = t - START - 1 - delay
    current = close[i]
    # Closed one-second bars are visible after one second plus the assumed delay.
    pv = np.r_[0., np.cumsum(volume)]
    bp = np.r_[0., np.cumsum(buy)]
    presence = np.r_[0, np.cumsum(volume > 0)]
    flow = []
    for width in (5, 15, 60):
        net_vol = pv[i + 1] - pv[i + 1 - width]
        net_buy = bp[i + 1] - bp[i + 1 - width]
        flow.extend((np.divide(2 * net_buy - net_vol, net_vol, out=np.zeros_like(net_vol), where=net_vol > 0),
                     np.log1p(net_vol), (presence[i + 1] - presence[i + 1 - width]) / width))
    ret = [np.log(current / close[i - steps]) * 10_000 for steps in (5, 15, 60, 180)]
    vol = np.sqrt(np.mean(
        np.diff(np.log(np.lib.stride_tricks.sliding_window_view(close, 31)[i - 30]), axis=1)**2, axis=1
    )) * 10_000
    price = np.column_stack((*ret, vol, ret[0] - ret[1] / 3))
    binance_features = np.column_stack((price, *flow))
    j = asof_minute(stamps, t, delay)
    fixed = np.maximum(j, 3)
    enough = ((j >= 3) & (stamps[fixed] + 60 + delay > t - 60)
              & (stamps[fixed] - stamps[fixed - 3] == 180)
              & (sizes[fixed] > 0) & (sizes[fixed - 1] > 0) & (sizes[fixed - 3] > 0))
    minute = np.log(prices[fixed] / prices[fixed - 1]) * 10_000
    longer = np.log(prices[fixed] / prices[fixed - 3]) * 10_000
    # Compare synchronized closed returns. Absolute spot price basis mixes USD and USDT.
    bit_reference = stamps[fixed] + 60 - START - 1
    synced = np.log(close[bit_reference] / close[np.maximum(bit_reference - 60, 0)]) * 10_000
    enough &= bit_reference >= 60
    combined = np.column_stack((binance_features, minute, longer, minute - synced,
                                np.log1p(sizes[fixed]), t - stamps[fixed] - 60))
    return {"binance_price": price, "binance_flow": binance_features, "cross_venue": combined}, enough, vol, ret[0]


def paired_hour_interval(delta, times, *, seed=90258):
    blocks = np.unique(times // 3600, return_inverse=True)[1]
    sums = np.bincount(blocks, weights=delta)
    counts = np.bincount(blocks)
    if len(sums) < 12:
        return None
    draws = np.random.default_rng(seed).integers(0, len(sums), size=(1500, len(sums)))
    statistics = sums[draws].sum(axis=1) / counts[draws].sum(axis=1)
    return {"hours": len(sums), "interval_95_diagnostic": np.quantile(statistics, [.025, .975]).tolist()}


def risk_intervals(actual, point, vol, times, cal, test):
    """Equal 80% simultaneous-hour target under constant or past-volatility width."""
    output = {}
    for family, scale in (("constant", np.ones_like(vol)), ("causal_volatility", np.maximum(vol, .05))):
        radius = block_radius((np.abs(actual[cal] - point[cal]) / scale[cal]), times[cal] // 3600)
        if radius is not None:
            width = radius * scale[test]
            output[family] = interval_report(actual[test], point[test] - width, point[test] + width, times[test] // 3600)
    return output


def stage_b(close, times, forecast, visible_prices, vol, h):
    """Spot-only fixture of a 60-second settlement average, using no contract quotes."""
    from scipy.special import ndtr

    hours = times - times % 900
    remaining = hours + 900 - times
    out = {}
    for stage in STAGES:
        rows = np.flatnonzero((remaining == stage) & (times >= TEST))
        if not len(rows):
            continue
        losses = {k: [] for k in ("threshold_sign", "zero_drift_average", "forecast_average")}
        for j in rows:
            end = hours[j] + 900 - START
            strike = close[hours[j] - START]
            # Bar i closes at wall-clock i+1. The actual scenario average uses the last 60 completed bars.
            grid = np.arange(end - 60, end)
            observed = grid <= visible_prices[j]
            future_times = grid[~observed] - visible_prices[j]
            reference = close[visible_prices[j]]
            mean = (close[grid[observed]].sum() + reference * len(future_times)) / 60
            sigma_unit = max(vol[j], .05) * reference / 10_000
            time_variance = sum(t * (2 * (len(future_times) - i) - 1) for i, t in enumerate(future_times)) / 60**2
            sd = sigma_unit * np.sqrt(time_variance)
            future_after_decision = grid[~observed] + START + 1 - times[j]
            weights = np.clip(future_after_decision / h, 0., 1.)
            effect = reference * forecast[j] / 10_000 * weights.sum() / 60
            actual = float(close[grid].mean() >= strike)
            for name, p in (("threshold_sign", float(reference >= strike)),
                            ("zero_drift_average", ndtr((mean - strike) / sd)),
                            ("forecast_average", ndtr((mean + effect - strike) / sd))):
                losses[name].append((p - actual)**2)
        out[stage] = {"markets": len(rows), "brier": {name: float(np.mean(loss)) for name, loss in losses.items()}}
    return out


def experiment(binance, bitstamp):
    from sklearn.linear_model import LogisticRegression, Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    close, volume, _ = binance
    decisions = np.arange(START + 300, END - max(HORIZONS), 5)
    report = {}
    for delay in LATENCIES:
        features, matched, volatility, momentum = traits(decisions, binance, bitstamp, delay)
        t = decisions[matched]
        current = t - START - 1
        report[delay] = {}
        for h in HORIZONS:
            actual = np.log(close[current + h] / close[current]) * 10_000
            observed = (volume[current] > 0) & (volume[current + h] > 0)
            fit = observed & (t + h < CAL)
            cal = observed & (t >= CAL) & (t + h < TEST)
            test = observed & (t >= TEST)
            direction = actual > 0
            called = (actual != 0)
            base = (momentum[matched][test] > 0).astype(float)
            def metrics(p, truth, mask):
                return {"brier": float(np.mean((p - truth)**2)), "correct": int(((p >= .5) == truth)[mask].sum()),
                        "directional_n": int(mask.sum())}
            # A flat outcome remains excluded from directional and binary calibration metrics.
            truth = direction[test]
            valid = called[test]
            at = t[test][valid]
            variants = {
                "momentum_sign": metrics(base[valid], truth[valid], np.ones(len(at), dtype=bool)),
                "fit_prevalence": metrics(np.full(len(at), direction[fit & called].mean()),
                                          truth[valid], np.ones(len(at), dtype=bool)),
            }
            brier_losses = {}
            for name, raw in features.items():
                x = raw[matched]
                classifier = make_pipeline(StandardScaler(), LogisticRegression(C=.4, max_iter=300))
                train_direction = fit & called
                classifier.fit(x[train_direction], direction[train_direction])
                probs = classifier.predict_proba(x[test])[:, 1][valid]
                brier_losses[name] = (probs - truth[valid])**2
                model = make_pipeline(StandardScaler(), Ridge(alpha=2))
                model.fit(x[fit], actual[fit])
                predicted = model.predict(x)
                results = metrics(probs, truth[valid], np.ones(len(at), dtype=bool))
                results["return_mae_bps"] = float(np.mean(np.abs(actual[test] - predicted[test])))
                results["intervals"] = risk_intervals(actual, predicted, volatility[matched], t, cal, test)
                if h == 10 and delay == 1 and name in ("binance_flow", "cross_venue"):
                    results["settlement_average_proxy"] = stage_b(
                        close, t, predicted, current - delay, volatility[matched], h)
                variants[name] = results
            report[delay][h] = {"attempts": int((t >= TEST).sum()), "spot_observed": int(test.sum()),
                                "flat": int((test & ~called).sum()), "fit": int(fit.sum()), "calibration": int(cal.sum()),
                                "return_persistence_mae_bps": float(np.mean(np.abs(actual[test]))),
                                "variants": variants,
                                "cross_vs_binance_flow_brier": paired_hour_interval(
                                    brier_losses["cross_venue"] - brier_losses["binance_flow"], at)}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("binance", "bitstamp", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    preflight()
    if args.out.exists():
        raise FileExistsError(args.out)
    result = experiment(*intake(args.binance, args.bitstamp))
    raw = _json_bytes({"sources": {"global_binance_proxy": BINANCE_SHA, "bitstamp": BITSTAMP_SHA},
                       "scope": "closed_spot_bars_without_receipt_clock", "split": [START, CAL, TEST, END],
                       "results": result})
    _new_file(args.out, raw)
    print(hashlib.sha256(raw).hexdigest())


if __name__ == "__main__":
    main()
