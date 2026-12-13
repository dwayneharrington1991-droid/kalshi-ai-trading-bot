"""Independent 10/15/20-second Bitcoin rebound ablation on fresh venue days."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from registry_fingerprints import closure
from research_engine_c_streamed import preflight
from research_master_coordination import guard_cohort
from research_sledgehammer_cohort import Registry, pinned_json
from research_road90_venue_precursor import DAY_S, day_epoch, features_and_labels, read_day
from research_road90_phase2_master_runner import _new_file

DAYS = tuple(f"2026-10-{i}" for i in range(17, 24))
HORIZONS = (10, 15, 20)
FAMILIES = {"price": tuple(range(4)), "standard_flow": tuple(range(10)),
            "impact_only": tuple(range(10, 16)), "price_plus_impact": (*range(4), *range(10, 16)),
            "combined": tuple(range(16))}
SCHEMA = "road90-venue-impact-90233/1"
HOUR = 3600
THRESHOLD = .65


def protocol_sha256():
    return sha256(json.dumps(closure((Path(__file__).stem,)), sort_keys=True).encode()).hexdigest()


def _impact(bars, t, side):
    price, buy, sell, count = bars
    # Two disjoint windows ending at t. The trailing 45 seconds define context
    # and the most recent 15 seconds supply the current price response.
    signed = side * (buy[t - 59:t + 1] - sell[t - 59:t + 1])
    volume = buy[t - 59:t + 1] + sell[t - 59:t + 1]
    px = np.log(price[t - 60:t + 1])
    returns = side * np.diff(px)
    recent, prior = signed[-15:], signed[:-15]
    v_now, v_prior = float(volume[-15:].sum()), float(volume[:-15].sum())
    now = float(recent.sum()) / max(v_now, 1e-12)
    preceding = float(prior.sum()) / max(v_prior, 1e-12)
    signed_ret = float(returns[-15:].sum())
    scale = float(np.sqrt(np.mean(returns[:-15] ** 2))) * np.sqrt(15)
    scaled = float(np.clip(signed_ret / max(scale, 1e-6), -20, 20))
    trend = float(np.sqrt(np.mean(returns[-15:] ** 2))) / max(scale / np.sqrt(15), 1e-6)
    intensity = float(count[t - 14:t + 1].sum()) / max(1., float(count[t - 59:t - 14].sum()) / 3.)
    return (now - preceding, max(0., -now) * max(0., scaled), max(0., now) * max(0., -scaled),
            abs(now) / (1. + abs(scaled)), float(np.log1p(trend)), float(np.log1p(intensity)))


def observations(bars, day, horizon):
    return [(day * DAY_S + t + 1, side, (*base, *_impact(bars, t, side)), outcome)
            for t, side, base, outcome in features_and_labels(bars, horizon)]


def _paired(rows, difference, horizon):
    blocks = {}
    for row, delta in zip(rows, difference):
        blocks.setdefault(row[0] // HOUR, []).append(delta)
    estimates = np.asarray([np.mean(blocks[key]) for key in sorted(blocks)])
    if len(estimates) < 8:
        return {"blocks": len(estimates), "delta": float(estimates.mean()) if len(estimates) else None, "ci95_family": None}
    rng = np.random.default_rng(90233 + horizon)
    draws = rng.choice(estimates, size=(5000, len(estimates)), replace=True).mean(axis=1)
    # Six primary comparisons (two baselines across the three horizons).
    alpha = .05 / (len(HORIZONS) * 2)
    return {"blocks": len(estimates), "delta": float(estimates.mean()),
            "ci95_family": np.quantile(draws, [alpha / 2, 1 - alpha / 2]).tolist()}


def _nonredundant(matrix, columns):
    """Fixed fit-only redundancy filter, applied identically to every family."""
    selected = []
    for i in columns:
        values = matrix[:, i]
        if np.std(values) <= 1e-12:
            continue
        if any(abs(float(np.corrcoef(values, matrix[:, j])[0, 1])) >= .995 for j in selected):
            continue
        selected.append(i)
    return selected or [columns[0]]


def evaluate(fit, calibration, assessment, horizon):
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    if horizon not in HORIZONS or any(not phase for phase in (fit, calibration, assessment)):
        raise ValueError("three nonempty registered phases are required")
    for earlier, later in ((fit, calibration), (calibration, assessment)):
        if max(row[0] for row in earlier) + horizon + 10 >= min(row[0] for row in later):
            raise ValueError("phases overlap, including outcome windows")
    for phase in (fit, calibration, assessment):
        if len({r[:2] for r in phase}) != len(phase):
            raise ValueError("duplicate venue decision")
    fit, calibration = ([r for r in phase if r[-1] is not None] for phase in (fit, calibration))
    if any(sum(r[-1] == side for r in phase) < 20 for phase in (fit, calibration) for side in (0, 1)):
        return {"status": "INSUFFICIENT_CLASS_SUPPORT", "assessment_decisions": len(assessment)}
    truth = np.asarray([-1 if r[-1] is None else r[-1] for r in assessment])
    known = truth >= 0
    scores, losses = {}, {}
    fit_matrix = np.asarray([r[2] for r in fit])
    for name, columns in FAMILIES.items():
        selected = _nonredundant(fit_matrix, columns)
        matrix = lambda rows: np.asarray([r[2] for r in rows])[:, selected]
        model = make_pipeline(StandardScaler(), LogisticRegression(C=.3, random_state=90233))
        model.fit(matrix(fit), [r[-1] for r in fit])
        calibrator = LogisticRegression(C=.3, random_state=90233)
        calibrator.fit(model.decision_function(matrix(calibration)).reshape(-1, 1), [r[-1] for r in calibration])
        values = calibrator.predict_proba(model.decision_function(matrix(assessment)).reshape(-1, 1))[:, 1]
        picked = values >= THRESHOLD
        successes, wrong = int(np.sum(picked & (truth == 1))), int(np.sum(picked & (truth == 0)))
        losses[name] = (values[known] - truth[known])**2
        scores[name] = {"fit_columns": selected, "warnings": int(picked.sum()), "right": successes, "wrong": wrong,
                        "unresolved_warnings": int(np.sum(picked & ~known)), "coverage": float(picked.mean()),
                        "precision_known": successes / (successes + wrong) if successes + wrong else None,
                        "brier": float(losses[name].mean()) if known.any() else None}
    matched = [r for r, valid in zip(assessment, known) if valid]
    primary = {base: _paired(matched, losses["combined"] - losses[base], horizon)
               for base in ("price", "standard_flow")}
    return {"status": "VENUE_ONLY_RESEARCH", "assessment_decisions": len(assessment), "resolved": len(matched),
            "positive_decisions": int(np.sum(truth == 1)), "scores": scores,
            "primary_combined_minus_baseline_brier": primary,
            "demonstrated_increment": all(p["ci95_family"] is not None and p["ci95_family"][1] < 0
                                           for p in primary.values())}


def write_manifest(archives, destination):
    """Pin actual publisher checksum sidecars; never infer or invent a digest."""
    hashes = {}
    for day in DAYS:
        name = f"BTCUSDT-trades-{day}.zip"
        checksum = archives / (name + ".CHECKSUM")
        if checksum.is_symlink() or checksum.stat().st_size > 512:
            raise ValueError("untrusted publisher checksum file")
        pins = checksum.read_text(encoding="ascii").split()
        if (len(pins) != 2 or pins[1].lstrip("*") != name or len(pins[0]) != 64
                or any(ch not in "0123456789abcdef" for ch in pins[0])):
            raise ValueError("unexpected publisher checksum contents")
        hashes[day] = pins[0]
    blob = json.dumps({"schema": SCHEMA, "source": "binance_global_spot_BTCUSDT_trades",
                       "protocol_sha256": protocol_sha256(), "days": hashes}, sort_keys=True).encode()
    _new_file(destination, blob)
    return sha256(blob).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for k in ("manifest", "protected", "archives"):
        parser.add_argument("--" + k, type=Path, required=True)
    for k in ("manifest", "protected"):
        parser.add_argument("--" + k + "-sha256", required=True)
    a = parser.parse_args()
    try:
        preflight()
        if any(p.is_symlink() or p.stat().st_size > 128 * 1024 for p in (a.manifest, a.protected)):
            raise ValueError("manifest path or size refused")
        m = pinned_json(a.manifest, a.manifest_sha256)
        protection = pinned_json(a.protected, a.protected_sha256)
        if (m.get("schema") != SCHEMA or m.get("source") != "binance_global_spot_BTCUSDT_trades"
                or m.get("protocol_sha256") != protocol_sha256() or set(m["days"]) != set(DAYS)
                or not isinstance(protection.get("windows"), list) or not protection["windows"]):
            raise ValueError("wrong study, source, dates or protection inventory")
        lo, hi = day_epoch(DAYS[0]), day_epoch(DAYS[-1]) + DAY_S
        for start, end in protection["windows"]:
            if (type(start) not in (int, float) or type(end) not in (int, float)
                    or not np.isfinite(start) or not np.isfinite(end) or not start < end or lo < end and start < hi):
                raise ValueError("invalid or overlapping protection window")
        guard_cohort(Registry(a.manifest_sha256, {"venue_only": (lo, hi)}, lo))
        daily = [read_day(a.archives / f"BTCUSDT-trades-{day}.zip", day, m["days"][day]) for day in DAYS]
        report = {}
        for horizon in HORIZONS:
            groups = [observations(bars, i, horizon) for i, bars in enumerate(daily)]
            phases = [sum(days, []) for days in (groups[:3], groups[3:5], groups[5:])]
            report[horizon] = evaluate(*phases, horizon)
        print(json.dumps({"scope": "BITCOIN_ONLY_EXCHANGE_EVENT_TIME", "horizons": report}, allow_nan=False))
    except (KeyError, ValueError, TypeError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
