"""Pre-registered venue-only Bitcoin rebound study for untouched October 1–7 archives.

Exchange event seconds here are historical timestamps, never live receipt clocks.
The study has no Kalshi labels, execution assumptions or delivery integration.
"""
from __future__ import annotations

import argparse
import csv
from datetime import date, datetime, timezone
from hashlib import sha256, file_digest
import io
import json
import math
from pathlib import Path
import zipfile

import numpy as np

from registry_fingerprints import closure
from research_engine_c_streamed import preflight
from research_master_coordination import guard_cohort
from research_sledgehammer_cohort import Registry, pinned_json

DAYS = tuple(f"2026-10-0{i}" for i in range(1, 8))
HORIZONS = (5, 10, 15, 20, 30, 45, 60, 120)
DAY_S = 86400
MAX_ARCHIVE_BYTES = 300 * 1024 * 1024
MAX_ROWS = 8_000_000
FIT, CAL = 3, 2
NAME = "road90-binance-event-rebound-90229/1"
ALPHA = .05


def protocol_sha256():
    return sha256(json.dumps(closure((Path(__file__).stem,)), sort_keys=True).encode()).hexdigest()


def day_epoch(day):
    return int(datetime.combine(date.fromisoformat(day), datetime.min.time(), tzinfo=timezone.utc).timestamp())


def read_day(file, day, expected):
    if file.is_symlink() or file.stat().st_size > MAX_ARCHIVE_BYTES:
        raise ValueError("archive path or compressed size refused")
    with file.open("rb") as source:
        if file_digest(source, "sha256").hexdigest() != expected:
            raise ValueError("archive SHA-256 mismatch")
    start = day_epoch(day)
    last = np.full(DAY_S, np.nan)
    buy, sell, count = np.zeros((3, DAY_S))
    previous_time, previous_id = None, None
    with zipfile.ZipFile(file) as archive:
        entries = archive.infolist()
        if len(entries) != 1 or entries[0].filename != f"BTCUSDT-trades-{day}.csv" or entries[0].file_size > 1024**3:
            raise ValueError("unexpected archive content")
        with archive.open(entries[0]) as raw:
            for i, row in enumerate(csv.reader(io.TextIOWrapper(raw, encoding="ascii")), 1):
                if i > MAX_ROWS or len(row) < 6 or row[5] not in ("True", "False", "true", "false"):
                    raise ValueError("invalid Binance trade or row budget")
                ident, px, size, event = int(row[0]), float(row[1]), float(row[2]), int(row[4])
                if (previous_id is not None and ident != previous_id + 1 or previous_time is not None and (
                        event < previous_time or event - previous_time > 60_000_000)):
                    raise ValueError("trade sequence gap or time reversal")
                second = event // 1_000_000 - start
                if not 0 <= second < DAY_S or not math.isfinite(px) or not math.isfinite(size) or px <= 0 or size <= 0:
                    raise ValueError("trade violates timestamp units, day or numeric bounds")
                previous_time, previous_id = event, ident
                last[second] = px
                (sell if row[5].lower() == "true" else buy)[second] += size
                count[second] += 1
    observed = np.flatnonzero(count)
    if not len(observed) or observed[0] > 60 or observed[-1] < DAY_S - 61:
        raise ValueError("archive lacks UTC day boundary coverage")
    # Index k represents data through the end of exchange second k. A decision
    # on that index starts at the next second boundary, never the start of k.
    values = np.maximum.accumulate(np.where(count > 0, np.arange(DAY_S), -1))
    valid = (values >= 0) & (np.arange(DAY_S) - values <= 2)
    prices = np.where(valid, last[values], np.nan)
    return prices, buy, sell, count


def features_and_labels(bars, horizon):
    if horizon not in HORIZONS:
        raise ValueError("unregistered spot rebound horizon")
    price, buy, sell, count = bars
    p = np.log(price)
    vol = np.r_[0., np.cumsum(buy + sell)]
    flow = np.r_[0., np.cumsum(buy - sell)]
    trades = np.r_[0., np.cumsum(count)]
    result = []
    end = len(p) - horizon - 10
    for t in range(60, end, 5):
        past, future = p[t - 60:t + 1], p[t + 1:t + horizon + 11]
        if not np.isfinite(past).all():
            continue
        complete = np.isfinite(future).all()
        for side in (1, -1):
            history = past * side
            # There must be at least 2 bp of prior loss in the studied direction,
            # and the 0.5 bp rebound cannot already be visible at the decision.
            low = float(np.min(history[-16:]))
            if history.max() - low < .0002 or history[-1] - low >= .00005:
                continue
            directional = future * side
            # A later new low updates the path; any small bounce must precede a distinct confirmation.
            trough, found = float(history[-1]), None
            for i, value in enumerate(directional if complete else ()):
                if value < trough:
                    trough, found = float(value), None
                if found is None and value - trough >= .00005:
                    found = i
                if found is not None and i > found and i - found <= 10 and value - trough >= .0002:
                    break
                if found is not None and i - found > 10:
                    found = None
            else:
                found = None
            onset = found + 1 if found is not None and found < horizon else None
            fraction = lambda end, width: (flow[end] - flow[end - width]) / max(1e-12, vol[end] - vol[end - width])
            k = t + 1
            q5, q15, q60 = (side * fraction(k, width) for width in (5, 15, 60))
            x = (float(history[-1] - history[-6]), float(history[-1] - history[-16]),
                 float(history.max() - low), float(np.abs(np.diff(history)).mean()),
                 q5, q15, q60, q15 - side * fraction(k - 15, 15),
                 math.log1p(trades[k] - trades[k - 5]), float(q15 * (history[-1] - history[-16]) < 0))
            result.append((t, side, x, int(onset is not None) if complete else None))
    return result


def evaluate(periods, horizon):
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    fit, cal, assess = periods
    fit = [r for r in fit if r[-1] is not None]
    cal = [r for r in cal if r[-1] is not None]
    if not fit or not cal or not assess or min(sum(r[-1] == y for r in phase) for y in (0, 1)
                                                for phase in (fit, cal)) < 20:
        return {"status": "INSUFFICIENT_EVENTS", "assessment_rows": len(assess)}
    report, raw = {}, {}
    observed = np.asarray([r[-1] if r[-1] is not None else -1 for r in assess])
    known = observed >= 0
    for name, columns in (("price_only", slice(0, 4)), ("price_plus_executed_pressure", slice(None))):
        prepare = lambda rows: np.asarray([r[-2][columns] for r in rows])
        model = make_pipeline(StandardScaler(), LogisticRegression(C=.3, random_state=90229))
        model.fit(prepare(fit), [r[-1] for r in fit])
        calibrator = LogisticRegression(C=.3, random_state=90229)
        calibrator.fit(model.decision_function(prepare(cal)).reshape(-1, 1), [r[-1] for r in cal])
        raw[name] = p = calibrator.predict_proba(model.decision_function(prepare(assess)).reshape(-1, 1))[:, 1]
        signal = p >= .65
        hits = int(np.sum(signal & (observed == 1)))
        report[name] = {"warnings": int(signal.sum()), "right": hits, "wrong": int(np.sum(signal & (observed == 0))),
                        "unresolved_warnings": int(np.sum(signal & ~known)), "missed": int(np.sum(observed == 1)) - hits,
                        "coverage": float(signal.mean()),
                        "brier": float(np.mean((p[known] - observed[known])**2)) if known.any() else None}
    loss = (raw["price_plus_executed_pressure"] - observed)**2 - (raw["price_only"] - observed)**2
    groups = {}
    for r, diff, verified in zip(assess, loss, known):
        if verified:
            groups.setdefault(r[0] // 3600, []).append(diff)
    by_hour = np.array([np.mean(groups[k]) for k in sorted(groups)])
    interval = None
    if len(by_hour) >= 8:
        rng = np.random.default_rng(90229 + horizon)
        means = rng.choice(by_hour, (5000, len(by_hour)), replace=True).mean(axis=1)
        # Family-wise intervals across the eight declared horizons.
        interval = np.quantile(means, [ALPHA / (2 * len(HORIZONS)), 1 - ALPHA / (2 * len(HORIZONS))]).tolist()
    return {"status": "VENUE_ONLY_RESEARCH", "assessment_rows": len(assess),
            "unresolved": int(np.sum(~known)), "positive_rows": int(np.sum(observed == 1)),
            "hour_blocks": len(groups), "hour_weighted_brier_difference": float(by_hour.mean()) if len(by_hour) else None,
            "corrected_block_interval": interval, "models": report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--protected", type=Path, required=True)
    parser.add_argument("--protected-sha256", required=True)
    parser.add_argument("--archives", type=Path, required=True)
    a = parser.parse_args()
    try:
        preflight()
        if any(p.is_symlink() or p.stat().st_size > 128 * 1024 for p in (a.manifest, a.protected)):
            raise ValueError("metadata path or size refused")
        manifest = pinned_json(a.manifest, a.manifest_sha256)
        excluded = pinned_json(a.protected, a.protected_sha256)
        if (manifest.get("schema") != NAME or manifest.get("source") != "binance_global_spot_BTCUSDT_trades"
                or manifest.get("protocol_sha256") != protocol_sha256()
                or not isinstance(excluded.get("windows"), list) or not excluded["windows"]
                or set(manifest["days"]) != set(DAYS)):
            raise ValueError("unregistered or incomplete historical cohort")
        lo, hi = day_epoch(DAYS[0]), day_epoch(DAYS[-1]) + DAY_S
        for bound in excluded["windows"]:
            start, end = bound
            if not (type(start) in (int, float) and type(end) in (int, float) and math.isfinite(start)
                    and math.isfinite(end) and start < end) or lo < end and start < hi:
                raise ValueError("historical cohort overlaps a protected or invalid interval")
        guard_cohort(Registry(a.manifest_sha256, {"venue_only": (lo, hi)}, lo))
        bars = [read_day(a.archives / f"BTCUSDT-trades-{d}.zip", d, manifest["days"][d]) for d in DAYS]
        out = {}
        for h in HORIZONS:
            days = [[(i * DAY_S + t, side, x, y) for t, side, x, y in features_and_labels(bar, h)]
                    for i, bar in enumerate(bars)]
            phases = [sum(phase, []) for phase in (days[:FIT], days[FIT:FIT + CAL], days[FIT + CAL:])]
            out[h] = evaluate(phases, h)
        print(json.dumps({"scope": "BITCOIN_ONLY_EXCHANGE_EVENT_TIME", "results": out}, allow_nan=False))
    except (ValueError, KeyError, TypeError, OSError, zipfile.BadZipFile) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
