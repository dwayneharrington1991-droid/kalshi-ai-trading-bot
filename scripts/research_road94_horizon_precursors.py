"""Multi-horizon BTC spot reversal, dynamic upside and timing research."""
from __future__ import annotations

import argparse
import hashlib
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import numpy as np

from research_engine_c_streamed import preflight
from research_master_coordination import guard_cohort
from research_road90_phase2_master_runner import _json_bytes, _new_file, _pinned
from research_sledgehammer_cohort import Registry

HORIZONS = (5, 10, 15, 20, 30, 45, 60, 120, 180, 300)
DELAYS = (3, 5, 10, 15)
ARCHIVE = "5287ff99a6fd0274c1926bf10acf326195d09737a92df278bad5fcf3ac6b7185"
START = 1793059200
DAY = 86400
STOP = START + 15 * DAY
# Market clocks in this public archive are venue event clocks.
TARGET_END, RISK_END, CAL_END = (START + d * DAY for d in (5, 8, 11))
MIN_SPOT_MOVE = 5.
PIPELINE_SECONDS = 2


def load(path):
    import pyarrow.parquet as pq

    guard_cohort(Registry(ARCHIVE, {"btc_spot_reversal": (START, STOP)}, 0))
    with ZipFile(BytesIO(_pinned(path, ARCHIVE, 16_000_000))) as archive:
        file = archive.getinfo("btc_seconds_2026-10-27_2026-11-12.parquet")
        if file.file_size > 25_000_000:
            raise ValueError("unexpected archive size")
        frame = pq.read_table(BytesIO(archive.read(file)), columns=["ts_sec", "close", "volume", "buy_vol"])
    ts, close, volume, buy = (frame[k].to_numpy() for k in frame.column_names)
    if (not np.array_equal(ts, np.arange(START, STOP)) or not np.isfinite([close, volume, buy]).all()
            or (close <= 0).any() or (volume < 0).any() or (buy < 0).any() or (buy - volume > 1e-8).any()):
        raise ValueError("spot identity, clock or volume out of bounds")
    return np.log(close) * 10_000, volume, buy


def feature_rows(log_bps, volume, buy):
    # A decision at grid second d sees only a completed bar ending by d.
    d = np.arange(120, len(log_bps) - max(HORIZONS), 10)
    end = d - 1
    y = log_bps[end]
    past = np.column_stack([y - log_bps[end - n] for n in (5, 10, 30, 60, 120)])
    direction = -np.sign(past[:, 3])
    seen = (np.abs(past[:, 3]) >= 2.) & (volume[end] > 0)
    accumulated = np.r_[0., np.cumsum(volume)]
    taker_buy = np.r_[0., np.cumsum(buy)]
    pressure = []
    for n in (5, 15, 30, 60):
        v = accumulated[d] - accumulated[d - n]
        b = taker_buy[d] - taker_buy[d - n]
        pressure.append(np.divide(2 * b - v, v, out=np.zeros_like(v), where=v > 0) * direction)
    xs = np.column_stack((past * direction[:, None], np.abs(past[:, 3]), direction))
    flow = np.column_stack((*pressure, pressure[0] - pressure[-1], pressure[1] * past[:, 1] * direction))
    return d[seen], direction[seen], xs[seen], flow[seen]


def observed_paths(log_bps, volume, decisions, directions, horizon):
    indices = decisions[:, None] + np.arange(horizon)
    valid = volume[indices] > 0
    paths = (log_bps[indices] - log_bps[decisions - 1, None]) * directions[:, None]
    return paths, valid


def first_events(paths, observed, targets):
    """Require a known path through target/stop and a trough before crossing."""
    hit = observed & (paths >= targets[:, None])
    stop = observed & (paths <= -MIN_SPOT_MOVE)
    unknown = ~observed
    size = paths.shape[1]
    def first(mask):
        return np.where(mask.any(axis=1), mask.argmax(axis=1), size)
    crossing, adverse, missing = (first(mask) for mask in (hit, stop, unknown))
    success = (crossing < adverse) & (crossing < missing) & (crossing < size)
    is_unknown = (missing < crossing) & (missing < adverse) & (missing < size)
    lead = np.full(len(paths), -1, dtype=int)
    for i in np.flatnonzero(success):
        prefix = paths[i, :crossing[i]]
        # Last low before the crossing is the proxy onset. A monotone move can start at the decision.
        lead[i] = len(prefix) - int(np.argmin(prefix[::-1])) if prefix.size and prefix.min() < 0 else 0
    return success, is_unknown, lead, crossing + 1


def calibration(raw, truth):
    from sklearn.isotonic import IsotonicRegression

    if len(truth) >= 100 and int(truth.sum()) >= 20 and int((~truth).sum()) >= 20:
        iso = IsotonicRegression(out_of_bounds="clip").fit(raw, truth.astype(float))
        return iso.predict
    return None


def score_policy(probability, d, truth, unknown, lead, crossing, threshold):
    selected = []
    used = set()
    for i in np.flatnonzero(probability >= threshold):
        block = int(d[i]) // 900
        if block not in used:
            used.add(block)
            selected.append(i)
    chosen = np.array(selected, dtype=int)
    report = {"calls": len(chosen), "market_proxy_blocks": len(set(d // 900)),
              "unknown_calls": int(unknown[chosen].sum()), "cases": {}}
    for delay in DELAYS:
        actionable = truth & (lead >= PIPELINE_SECONDS + delay + 10)
        positives = set(d[actionable] // 900)
        good = chosen[actionable[chosen]]
        report["cases"][delay] = {
            "correct": len(good), "wrong_or_unusable": int((~actionable[chosen] & ~unknown[chosen]).sum()),
            "positive_blocks": len(positives), "precision_all_warnings": len(good) / len(chosen) if len(chosen) else None,
            "recall_by_block": len(good) / len(positives) if positives else None,
            "median_usable_onset_lead_s": float(np.median(lead[good] - PIPELINE_SECONDS - delay)) if len(good) else None,
            "median_time_to_target_s": float(np.median(crossing[good])) if len(good) else None,
        }
    return report


def experiment(log_bps, vol, buy):
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.linear_model import LogisticRegression, Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    d, directions, price, flow = feature_rows(log_bps, vol, buy)
    t = d + START
    output = {}
    for h in HORIZONS:
        paths, observed = observed_paths(log_bps, vol, d, directions, h)
        known_path = observed.all(axis=1)
        target_fit = (t + h < TARGET_END) & known_path
        risk = (t >= TARGET_END) & (t + h < RISK_END)
        cal = (t >= RISK_END) & (t + h < CAL_END)
        test = t >= CAL_END
        peak = np.maximum(0, paths.max(axis=1))
        regressor = HistGradientBoostingRegressor(loss="quantile", quantile=.6, max_iter=35,
                                                   max_leaf_nodes=7, early_stopping=False, random_state=90272)
        regressor.fit(price[target_fit], peak[target_fit])
        pooled = max(MIN_SPOT_MOVE, float(np.quantile(peak[target_fit], .6)))
        target = np.maximum(MIN_SPOT_MOVE, regressor.predict(price))
        truth, unknown, lead, crossing = first_events(paths, observed, target)
        test_peaks = test & known_path
        report = {"assessed_decisions": int(test.sum()), "complete_peak_paths": int(test_peaks.sum()),
                  "target_hit_rows": int((test & truth).sum()), "unresolved_rows": int((test & unknown).sum()),
                  "pooled_peak_mae_bps": float(np.abs(peak[test_peaks] - pooled).mean()),
                  "conditional_peak_mae_bps": float(np.abs(peak[test_peaks] - target[test_peaks]).mean()), "models": {}}
        output[h] = report
        for family, x in (("price", price), ("price_plus_flow", np.column_stack((price, flow)))):
            x = np.column_stack((x, target))
            observed_risk, observed_cal, observed_test = (mask & ~unknown for mask in (risk, cal, test))
            if len(set(truth[observed_risk])) < 2:
                continue
            model = make_pipeline(StandardScaler(), LogisticRegression(C=.25))
            model.fit(x[observed_risk], truth[observed_risk])
            p_cal = model.predict_proba(x[observed_cal])[:, 1]
            p_test = model.predict_proba(x[test])[:, 1]
            adjust = calibration(p_cal, truth[observed_cal])
            p = adjust(p_test) if adjust is not None else p_test
            baseline = truth[observed_risk].mean()
            keep = ~unknown[test]
            reached_fit = risk & truth
            reached_test = test & truth
            timing = {}
            if reached_fit.sum() >= 20 and reached_test.any():
                time_model = make_pipeline(StandardScaler(), Ridge(alpha=5.))
                time_model.fit(x[reached_fit], np.log(crossing[reached_fit]))
                predicted_time = np.clip(np.exp(time_model.predict(x[reached_test])), 1, h)
                timing = {"cases": int(reached_test.sum()),
                          "fit_median_mae_s": float(np.mean(np.abs(crossing[reached_test] - np.median(crossing[reached_fit])))),
                          "conditional_mae_s": float(np.mean(np.abs(crossing[reached_test] - predicted_time)))}
            report["models"][family] = {
                "fit_prevalence_brier": float(np.mean((baseline - truth[observed_test])**2)),
                "resolved_brier": float(np.mean((p[keep] - truth[observed_test])**2)),
                "isotonic_fit": adjust is not None, "conditional_target_time": timing,
                "warning_50_percent": score_policy(p, d[test], truth[test], unknown[test], lead[test], crossing[test], .5),
                "warning_94_percent": score_policy(p, d[test], truth[test], unknown[test], lead[test], crossing[test], .94),
            }
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    a = parser.parse_args()
    preflight()
    if a.out.exists():
        raise FileExistsError(a.out)
    result = experiment(*load(a.archive))
    raw = _json_bytes({"scope": "spot_only_no_receipt_clock_or_contract_prices", "archive_sha256": ARCHIVE,
                       "bounds": [START, TARGET_END, RISK_END, CAL_END, STOP], "results": result})
    _new_file(a.out, raw)
    print(hashlib.sha256(raw).hexdigest())


if __name__ == "__main__":
    main()
