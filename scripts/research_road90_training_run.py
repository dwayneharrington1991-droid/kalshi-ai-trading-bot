"""Longer training run (R90-190): a separate scheduled task (2-hour limit) so the 5-minute eligibility task cannot kill it.

Reads the eligibility marker written by research_road90_training_job. With no eligible files it does nothing.
With eligible files it builds labelled rows (research_road90_labelled_loader) from the shadow logs and the price series,
fits MASTER weights on a chronological train split (research_road90_master_fit), and writes a unique registration.
Price series come from the eligible recordings (research_road90_ask_series). With no labelled rows it reports awaiting_data.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_training_orchestrator as TO  # noqa: E402
import research_road90_master_fit as MF  # noqa: E402
import research_road90_labelled_loader as LL  # noqa: E402
import research_road90_ask_series as AS  # noqa: E402
from research_road90_training_cache import train  # noqa: E402
from research_road90_worker_budget import HOME_LOCK, set_memory_limit, worker_slot  # noqa: E402

HOME = Path.home() / ".kalshi-research"
MARKER = HOME / "training_eligible.json"
OUT_DIR = HOME / "training"
SHADOW_DIR = HOME / "shadow"
RECORD_DIR = HOME / "recordings"


def default_ask_series(files) -> dict:
    """Both sides' executable ask series from the eligible recordings only (never from unmarked files)."""
    top = AS.top_series_from_recordings([RECORD_DIR / f for f in files])
    return {tk: {"yes": AS.side_ask_series(v, "yes"), "no": AS.side_ask_series(v, "no")} for tk, v in top.items()}


OUTCOME_S = 120.0    # longest label window (approved horizons up to 120 s)


# Registered feature lookbacks per engine: seconds of history read before the decision, taken from the code.
#   D: engine_d.py CONTEXT_S = 300 (reads mids[-300:]).
#   J: engine_j_pipeline.py build_features reads back 60 s from t-15 s, so the deepest read is 75 s.
# Any engine NOT listed here FAILS CLOSED (its rows are excluded). Engine C (neural) is not registered: its checkpoint
# input length has not been verified from the manifest.
CONTEXT_BY_ENGINE: dict = {"D": 300.0, "J": 75.0}


def row_windows_clear(t: float, windows, *, engine_id=None, horizon_s=None) -> bool:
    """The WHOLE window a row touches must avoid every protected window: feature context
    [t - lookback(engine), t] and outcome window [t, t + horizon]. Unknown lookback or horizon: not clear."""
    if engine_id not in CONTEXT_BY_ENGINE or horizon_s is None:
        return False
    context = CONTEXT_BY_ENGINE[engine_id]
    horizon = float(horizon_s)
    lo, hi = t - context, t + horizon
    return not any(not (hi < a or lo > b) for a, b in windows)


def exclude_protected(rows: list, windows) -> list:
    """Keep only rows whose full feature and outcome windows are clear of protected windows.
    No windows file means NO rows (fail closed)."""
    if windows is None:
        return []
    return [r for r in rows if row_windows_clear(r["t"], windows, engine_id=r.get("engine_id"),
                                                 horizon_s=r.get("horizon_s"))]


def evaluate_holdout(rows: list, weights: dict, cut: float) -> dict:
    """Chronological holdout (t > cut): MASTER = weighted mean of engine probabilities (weights fitted before cut).
    Reports Brier and calibration bins. No after-fee profit: no executable exit labels exist yet."""
    held = [r for r in rows if r["t"] > cut and r["engine_id"] in weights]
    if not held:
        return {"n_holdout": 0, "status": "awaiting_data"}
    by_t: dict = {}
    for r in held:
        by_t.setdefault((r["t"], r["market_ticker"], r["side"], r["horizon_s"]), []).append(r)
    preds = []
    for key, group in by_t.items():
        total = sum(weights[g["engine_id"]] for g in group)
        p = sum(weights[g["engine_id"]] * g["probability"] for g in group) / total
        preds.append((p, group[0]["label"]))
    brier = sum((p - y) ** 2 for p, y in preds) / len(preds)
    bins = [[0, 0.0, 0.0] for _ in range(5)]
    for p, y in preds:
        b = min(4, int(p * 5))
        bins[b][0] += 1
        bins[b][1] += p
        bins[b][2] += y
    calib = [{"n": n, "mean_pred": (sp / n if n else None), "freq": (sy / n if n else None)} for n, sp, sy in bins]
    return {"n_holdout": len(preds), "status": "evaluated", "brier_master": brier, "calibration": calib,
            "after_fee_profit": "not measured: no executable exit labels"}


def one_run(ask_series_fn=None, shadow_dir: Path = SHADOW_DIR, out_dir: Path = OUT_DIR,
            marker: Path = MARKER, min_n: int = MF.MIN_N_DEFAULT, protected=None, *,
            recording_dir: Path = RECORD_DIR, worker_lock: Path = HOME_LOCK) -> dict:
    import research_road90_eligibility as ELIG

    if ELIG.emergency_stopped():
        return {"status": "emergency_stop", "fitted": False}
    with worker_slot(worker_lock) as acquired:
        if not acquired:
            return {"status": "skipped_duplicate", "fitted": False}
        return _train(ask_series_fn, shadow_dir, out_dir, marker, min_n, protected, recording_dir)


def _train(ask_series_fn, shadow_dir, out_dir, marker, min_n, protected, recording_dir):
    if protected is None:
        import research_road90_eligibility as ELIG
        protected = ELIG.load_protected()
    files = json.loads(marker.read_text(encoding="utf-8")).get("eligible_files", []) if marker.exists() else []
    if ask_series_fn is None:
        return TO.run_once(lambda: protected is not None and bool(files), lambda: files,
                           lambda eligible: train(eligible, recording_dir, shadow_dir, out_dir, protected,
                                                  row_windows_clear, min_n), out_dir)

    def eligible():
        return bool(files)

    def load_rows():
        logs = sorted(Path(shadow_dir).glob("shadow_*.jsonl"))
        rows = LL.build_training_rows(logs, ask_series_fn(files))
        return exclude_protected(rows, protected)

    def fit(rows):
        if not rows:
            return {"status": "awaiting_data", "reason": "no labelled rows (price series not available)"}
        times = sorted(r["t"] for r in rows)
        cut = times[int(len(times) * 0.7)]          # chronological split: last 30% is never used for the fit
        train = [r for r in rows if r["t"] <= cut]
        fitted = MF.fit_weights(train, train_end_t=cut, scored_start_t=cut, min_n_per_engine=min_n)
        if fitted.get("status") != "fitted":
            return fitted
        ev = evaluate_holdout(rows, fitted["weights"], cut)
        return {**fitted, "evaluation": ev}

    return TO.run_once(eligible, load_rows, fit, out_dir)


if __name__ == "__main__":
    set_memory_limit(os.environ.get("ROAD90_TRAIN_MEMORY_MIB", "1536"))
    print(json.dumps(one_run(), indent=1))
