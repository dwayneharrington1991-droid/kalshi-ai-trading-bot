"""Checkpointed Bitcoin candle tournament. No exchange execution or subminute claims."""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from hashlib import file_digest, sha256
import json
from pathlib import Path

import numpy as np

from registry_fingerprints import closure
from research_engine_c_streamed import preflight
from research_master_coordination import guard_cohort
from research_road90_phase2_master_runner import _json_bytes, _new_file, _pinned
from research_sledgehammer_cohort import KNOWN_EXCLUSIONS, Registry, span

SOURCE_SHA = "d3a20645ae9d23a6fe41ad4864ce7a4088f1c713affa12b4c4bb8958b88900c9"
SPLITS = ("2026-04-15", "2026-05-15", "2026-06-01", "2026-06-15", "2026-07-01", "2026-08-01")
FAMILIES = ("momentum", "channel_position", "acceleration", "range_normalized_return", "volume_interaction")
LOOKBACKS = (3, 5, 10, 20, 30)
CUTS = (.50, .53, .56, .60)
HORIZONS = (1, 2, 5, 6, 15)
TARGETS = ("terminal_reversal", "direction")
MIN_COVERAGE = .05
FINALISTS = 3
MAX_BARS = 160_000


@dataclass(frozen=True)
class Strategy:
    family: str
    lookback: int
    confidence: float

    @property
    def id(self):
        return f"{self.family}/{self.lookback}/{self.confidence:.2f}"


def strategies():
    # The first batch covers every family and lookback at the neutral cut.
    return [Strategy(f, w, c) for c in CUTS for f in FAMILIES for w in LOOKBACKS]


def splits():
    return tuple(int(datetime.fromisoformat(x).replace(tzinfo=timezone.utc).timestamp()) for x in SPLITS)


def check_window():
    start, *_, end = splits()
    guard_cohort(Registry(SOURCE_SHA, {"tournament": (start, end)}, start))
    for bounds in KNOWN_EXCLUSIONS:
        low, high = span(bounds)
        if start < high and low < end:
            raise ValueError("tournament overlaps an explored window")
    if end > int(datetime(2026, 10, 1, tzinfo=timezone.utc).timestamp()):
        raise ValueError("tournament must precede the October and December studies")


def bars(path, *, assessment):
    """Stream pinned UTC minute opens. Zero-volume minutes break complete windows."""
    import csv

    check_window()
    if path.is_symlink() or path.stat().st_size > 60_000_000:
        raise ValueError("untrusted or oversized source")
    with path.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != SOURCE_SHA:
            raise ValueError("source digest mismatch")
    beginning, *_, development_end, assessment_end = splits()
    end = assessment_end if assessment else development_end
    seen = []
    previous = beginning - 60
    with path.open(encoding="ascii", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != ["timestamp", "open", "high", "low", "close", "volume"]:
            raise ValueError("unexpected OHLCV schema")
        for raw in reader:
            stamp = int(raw["timestamp"])
            if stamp >= end:
                break
            if stamp < beginning:
                continue
            if stamp <= previous or stamp % 60:
                raise ValueError("nonchronological, duplicate or nonaligned minute")
            previous = stamp
            opn, hi, low, close, volume = (float(raw[k]) for k in ("open", "high", "low", "close", "volume"))
            if not all(np.isfinite([opn, hi, low, close, volume])) or not (
                0 < low <= min(opn, close) <= max(opn, close) <= hi and volume >= 0
            ):
                raise ValueError("invalid candle")
            seen.append((stamp, close, hi, low, volume))
            if len(seen) > MAX_BARS:
                raise ValueError("minute budget exceeded")
    if not seen or int(seen[-1][0]) != end - 60:
        raise ValueError("source ends before planned phase")
    return np.asarray(seen)


def feature_matrices(data):
    """Compute all causal transforms once. Features are keyed by closed candle time."""
    from numpy.lib.stride_tricks import sliding_window_view

    starts, close, high, low, volume = data.T
    log_close = np.log(close)
    stamps = starts.astype("int64") + 60
    widest = max(LOOKBACKS)
    good = (volume > 0) & (np.r_[True, np.diff(stamps) == 60])
    missing = np.r_[0, np.cumsum(~good)]
    i = np.arange(widest, len(data))
    usable = missing[i + 1] == missing[i - widest]
    anchor = log_close[i] - log_close[i - 5]
    features = {}
    for width in LOOKBACKS:
        returns = log_close[i] - log_close[i - width]
        recent = log_close[i] - log_close[i - max(1, width // 2)]
        lo = sliding_window_view(low, width).min(axis=1)[i - width + 1]
        hi = sliding_window_view(high, width).max(axis=1)[i - width + 1]
        range_log = np.maximum(np.log(hi / lo), 1e-8)
        current_volume = volume[i]
        volume_ref = sliding_window_view(volume, width).mean(axis=1)[i - width]
        values = (returns, (2 * close[i] - hi - lo) / np.maximum(hi - lo, 1e-8),
                  recent - returns * (max(1, width // 2) / width), returns / range_log,
                  returns * np.log1p(current_volume / np.maximum(volume_ref, 1e-10)))
        for family, value in zip(FAMILIES, values, strict=True):
            features[family, width] = value
    return i, stamps[i], usable, anchor, features, missing


def samples(data, horizon, target, shared):
    decisions, times, usable, anchor, features, missing = shared
    stop = np.minimum(decisions + horizon, len(data) - 1)
    known = (stop == decisions + horizon) & (missing[stop + 1] == missing[decisions + 1])
    delta = np.log(data[stop, 1] / data[decisions, 1])
    if target == "terminal_reversal":
        opportunity = np.abs(anchor) >= .0005
        label = -np.sign(anchor) * delta >= .0003
        # Positive-event warning baseline increases when five-minute momentum stalls.
        baseline_feature = -(np.log(data[decisions, 1] / data[decisions - 1, 1])) * np.sign(anchor)
        aligned = {key: -np.sign(anchor) * val for key, val in features.items()}
    else:
        opportunity = np.ones(len(decisions), dtype=bool)
        label = delta > 0
        known &= delta != 0
        baseline_feature = anchor
        aligned = features
    keep = usable & opportunity
    return times[keep], label[keep], known[keep], baseline_feature[keep], {
        key: val[keep] for key, val in aligned.items()
    }


def fit_bins(x, y):
    edges = np.unique(np.quantile(x, np.arange(1, 8) / 8))
    groups = np.searchsorted(edges, x, side="right")
    n = len(edges) + 1
    prior = float(np.mean(y))
    return edges, (np.bincount(groups, weights=y, minlength=n) + 8 * prior) / (
        np.bincount(groups, minlength=n) + 8)


def probabilities(model, x):
    edges, values = model
    return values[np.searchsorted(edges, x, side="right")]


def metrics(p, base, y, known, cut, *, reversal):
    picked = p >= cut if reversal else np.maximum(p, 1 - p) >= cut
    direction = p >= .5
    observed = picked & known
    correct = (direction == y) & observed
    base_correct = ((base >= .5) == y) & observed
    numerator = int(np.sum(correct)) - int(np.sum(base_correct))
    positive = known & y
    return {
        "decisions": len(y), "calls": int(picked.sum()), "coverage": float(picked.mean()),
        "correct": int(correct.sum()), "wrong": int((observed & ~correct).sum()),
        "unresolved_calls": int((picked & ~known).sum()), "unresolved_opportunities": int((~known).sum()),
        "matched_baseline_correct": int(base_correct.sum()),
        "accuracy": float(correct.sum() / observed.sum()) if observed.any() else None,
        "matched_accuracy_gain": float(numerator / observed.sum()) if observed.any() else None,
        "gain_per_opportunity": numerator / len(y),
        "positive_outcomes": int(positive.sum()),
        "recall_positive": float((observed & y & direction).sum() / positive.sum()) if positive.any() else None,
        "brier_all_known": float(np.mean((p[known] - y[known]) ** 2)) if known.any() else None,
        "baseline_brier_all_known": float(np.mean((base[known] - y[known]) ** 2)) if known.any() else None,
    }


def fold_batches(data, horizon, target, *, assessment, shared):
    times, y, known, base_x, features = samples(data, horizon, target, shared)
    boundaries = splits()[1:]
    windows = [(boundaries[-2], boundaries[-1])] if assessment else list(zip(boundaries[:3], boundaries[1:4]))
    for lo, hi in windows:
        fit = known & (times + horizon * 60 < lo)
        # Exclude boundary-horizon decisions from every fold rather than resolving them with adjacent data.
        test = (times >= lo) & (times + horizon * 60 < hi)
        if min(int(fit.sum()), int(test.sum())) < 200 or len(np.unique(y[fit])) != 2:
            raise ValueError("insufficient fold support")
        baseline = probabilities(fit_bins(base_x[fit], y[fit]), base_x[test])
        output = {}
        for key, x in features.items():
            output[key] = probabilities(fit_bins(x[fit], y[fit]), x[test])
        yield output, baseline, y[test], known[test], times[test]


def _interval(p, base, y, known, times, cut, reversal, comparisons):
    picked = known & ((p >= cut) if reversal else (np.maximum(p, 1 - p) >= cut))
    if not picked.any():
        return None
    diff = ((p[picked] >= .5) == y[picked]).astype(float) - ((base[picked] >= .5) == y[picked])
    days, index = np.unique(times[picked] // 86400, return_inverse=True)
    if len(days) < 10:
        return None
    sizes = np.bincount(index)
    totals = np.bincount(index, weights=diff)
    selected = np.random.default_rng(90240).integers(len(days), size=(8_000, len(days)))
    boot = totals[selected].sum(axis=1) / sizes[selected].sum(axis=1)
    a = .05 / (2 * comparisons)
    return {"days_with_calls": len(days), "familywise_95pct": np.quantile(boot, [a, 1 - a]).tolist()}


def screening(batches, selected, target):
    rows = {}
    # Identical call vectors are visible and eliminated from final selection within a candidate group.
    for strategy in selected:
        scores, masks = [], []
        for output, base, y, known, _ in batches:
            p = output[strategy.family, strategy.lookback]
            scores.append(metrics(p, base, y, known, strategy.confidence, reversal=target == "terminal_reversal"))
            pick = p >= strategy.confidence if target == "terminal_reversal" else np.maximum(p, 1 - p) >= strategy.confidence
            masks.append(np.where(pick, np.where(p >= .5, 2, 1), 0).astype("uint8").tobytes())
        rows[strategy.id] = {
            "strategy": asdict(strategy), "folds": scores,
            "prediction_fingerprint": sha256(b"".join(masks)).hexdigest(),
            "eligible": all(m["coverage"] >= MIN_COVERAGE and m["gain_per_opportunity"] > 0 for m in scores),
            "worst_fold_gain_per_opportunity": min(m["gain_per_opportunity"] for m in scores),
            "mean_gain_per_opportunity": float(np.mean([m["gain_per_opportunity"] for m in scores])),
        }
    return rows


def source_binding():
    return sha256(_json_bytes({"files": closure((Path(__file__).stem,)), "source_sha256": SOURCE_SHA,
                              "numpy": np.__version__, "cohorts": SPLITS})).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("screen", "freeze", "assess"))
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--count", type=int, choices=(25, 100), default=100)
    parser.add_argument("--frozen-sha256")
    args = parser.parse_args()
    preflight()
    args.state.mkdir(mode=0o700, parents=True, exist_ok=True)
    binding = source_binding()
    freeze = args.state / "finalists.json"
    catalog = strategies()
    jobs = [(target, horizon) for target in TARGETS for horizon in HORIZONS]
    if args.mode == "screen":
        data = None
        for target, horizon in jobs:
            path = args.state / f"development-{args.count}-{target}-{horizon}.json"
            if path.exists():
                record = json.loads(path.read_bytes())
                if (record["binding"] != binding or record["target"] != target or record["horizon_minutes"] != horizon
                        or set(record["strategies"]) != {s.id for s in catalog[:args.count]}):
                    raise ValueError("checkpoint binding, case or configuration mismatch")
                continue
            if data is None:
                data = bars(args.data, assessment=False)
                shared = feature_matrices(data)
            previous = args.state / f"development-25-{target}-{horizon}.json"
            results = {}
            if args.count == 100 and previous.exists():
                checkpoint = json.loads(previous.read_bytes())
                if (checkpoint["binding"] != binding or checkpoint["target"] != target
                        or checkpoint["horizon_minutes"] != horizon
                        or set(checkpoint["strategies"]) != {s.id for s in catalog[:25]}):
                    raise ValueError("initial batch checkpoint mismatch")
                results = checkpoint["strategies"]
            batches = list(fold_batches(data, horizon, target, assessment=False, shared=shared))
            results.update(screening(batches, [s for s in catalog[:args.count] if s.id not in results], target))
            _new_file(path, _json_bytes({"binding": binding, "target": target, "horizon_minutes": horizon,
                                        "strategies": results}))
        print(json.dumps({"screened_configurations": args.count, "target_horizon_cases": len(jobs)}))
        return
    if args.mode == "freeze":
        out = {}
        for target, horizon in jobs:
            record = json.loads((args.state / f"development-100-{target}-{horizon}.json").read_bytes())
            if (record["binding"] != binding or record["target"] != target or record["horizon_minutes"] != horizon
                    or set(record["strategies"]) != {s.id for s in catalog}):
                raise ValueError("incomplete or incompatible development")
            ranked = sorted(record["strategies"].values(), key=lambda r: (
                not r["eligible"], -r["worst_fold_gain_per_opportunity"], -r["mean_gain_per_opportunity"],
                json.dumps(r["strategy"], sort_keys=True)))
            seen = set()
            selected = []
            for candidate in ranked:
                if candidate["eligible"] and candidate["prediction_fingerprint"] not in seen:
                    selected.append(candidate["strategy"])
                    seen.add(candidate["prediction_fingerprint"])
                if len(selected) == FINALISTS:
                    break
            out[f"{target}/{horizon}"] = selected
        blob = _json_bytes({"binding": binding, "finalists": out})
        _new_file(freeze, blob)
        print(sha256(blob).hexdigest())
        return
    sealed = json.loads(_pinned(freeze, args.frozen_sha256, 128_000))
    path = args.state / "assessment.json"
    if path.exists() or sealed["binding"] != binding:
        raise ValueError("assessment is already recorded or binding differs")
    winners = sealed["finalists"]
    if set(winners) != {f"{target}/{horizon}" for target, horizon in jobs} or any(
        len(items) > FINALISTS or len({Strategy(**item).id for item in items}) != len(items)
        or any(Strategy(**item) not in catalog for item in items)
        for items in winners.values()
    ):
        raise ValueError("malformed frozen configurations")
    output = {}
    if any(winners.values()):
        data = bars(args.data, assessment=True)
        shared = feature_matrices(data)
        comparisons = sum(map(len, winners.values()))
        for target, horizon in jobs:
            chosen = winners[f"{target}/{horizon}"]
            if not chosen:
                continue
            (scores, base, y, known, times), = fold_batches(data, horizon, target, assessment=True, shared=shared)
            for config in chosen:
                strategy = Strategy(**config)
                p = scores[strategy.family, strategy.lookback]
                reversal = target == "terminal_reversal"
                output[f"{target}/{horizon}/{strategy.id}"] = {
                    **metrics(p, base, y, known, strategy.confidence, reversal=reversal),
                    "paired_accuracy_gain_interval": _interval(
                        p, base, y, known, times, strategy.confidence, reversal, comparisons),
                }
    _new_file(path, _json_bytes({"binding": binding, "freeze_sha256": args.frozen_sha256, "results": output}))
    print(path)


if __name__ == "__main__":
    main()
