"""MASTER weight fitting (R90-188). DEVELOPMENT ONLY. Research only.

fit_weights(rows, *, train_end_t, scored_start_t, min_n_per_engine):
  rows: list of dicts {"t": decision time, "label": 0/1, "engine_id": str, "probability": float} for ONE label and horizon.
  - Uses ONLY rows with t <= train_end_t (chronological TRAIN split). Rows at or after scored_start_t are never read.
  - Requires train_end_t <= scored_start_t, and at least min_n_per_engine labelled rows for every engine that has rows.
  - Weight per engine = 1 / (Brier score on TRAIN + EPS), normalised. Deterministic; no outcome-tuned search.
  - Returns a registration dict for research_road90_master_interface, or status "awaiting_data" when the gate is not met.
No predictive claim is made by the fit itself.
"""
from __future__ import annotations

MIN_N_DEFAULT = 200
EPS = 1e-3


def fit_weights(rows: list, *, train_end_t: float, scored_start_t: float, min_n_per_engine: int = MIN_N_DEFAULT) -> dict:
    if train_end_t > scored_start_t:
        return {"status": "refused", "reason": "train split overlaps the scored period"}
    by_engine: dict = {}
    for r in rows:
        if r["t"] > train_end_t:
            continue  # never read rows after the train split
        if r.get("label") not in (0, 1) or r.get("probability") is None:
            continue
        by_engine.setdefault(r["engine_id"], []).append(r)
    groups = [(e, len(v), sum((r["probability"] - r["label"]) ** 2 for r in v) / len(v))
              for e, v in by_engine.items()]
    return fit_brier_stats(groups, train_end_t, min_n_per_engine)


def fit_brier_stats(groups, train_end_t, min_n_per_engine):
    if not groups:
        return {"status": "awaiting_data", "reason": "no labelled train rows"}
    short = {e: n for e, n, _ in groups if n < min_n_per_engine}
    if short:
        return {"status": "awaiting_data", "reason": "below minimum sample", "short": short}
    raw = {e: 1.0 / (brier + EPS) for e, _, brier in groups}
    total = sum(raw.values())
    return {"status": "fitted", "weights": {e: w / total for e, w in raw.items()},
            "fitted_on_end_t": float(train_end_t), "n_train": {e: n for e, n, _ in groups},
            "claim": "fit on train split only; no accuracy claim"}
