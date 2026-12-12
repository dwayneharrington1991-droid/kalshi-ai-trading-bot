"""MASTER versus baselines on the dev-bundle holdout, all variants scored on the SAME matched rows (DEVELOPMENT ONLY).
MASTER = bare fixed-weight logit average of D and E (no gates, so every matched row is combined).
Baselines: momentum_60s (sign-free rank score), entry-ask price-only (cheaper entries scored higher), constant base rate.
Also reports a paired bootstrap on AUC differences (resampled over rows, B=2000, seed fixed)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
from sklearn.metrics import roc_auc_score

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_ablation as AB  # noqa: E402
import research_road90_baseline as B  # noqa: E402


def main():
    rows = AB.per_row_scores()
    m = [r for r in rows if r["D"] is not None and r["E"] is not None]
    y = np.array([r["y"] for r in m])
    master = np.array([AB.combine_bare(r, ["D", "E"]) for r in m])
    e_alone = np.array([r["E"] for r in m])
    mom = np.array([r["mom"] if r["mom"] is not None else 0.0 for r in m], dtype=float)
    price = np.array([-r["ask"] for r in m], dtype=float)   # cheaper entry scored higher
    res = {"status": "development_only", "rows": len(m), "positives": int(y.sum())}
    base = y.mean()
    res["constant_brier"] = round(base * (1 - base), 6)
    scores = {"MASTER_bare_D_E": master, "E_alone": e_alone, "momentum_60s": mom, "entry_ask_price_only": price}
    res["variants"] = {k: {"auc": round(float(roc_auc_score(y, v)), 4),
                           "brier": round(float(np.mean((v - y) ** 2)), 6) if k != "entry_ask_price_only" else None}
                       for k, v in scores.items()}
    res["entry_ask_distinct_values"] = int(len(set(price.tolist())))
    rng = np.random.default_rng(0)
    diffs = []
    for _ in range(2000):
        idx = rng.integers(0, len(y), len(y))
        if y[idx].min() == y[idx].max():
            continue
        diffs.append(roc_auc_score(y[idx], master[idx]) - roc_auc_score(y[idx], mom[idx]))
    diffs = np.array(diffs)
    res["master_minus_momentum_auc_bootstrap"] = {"mean": round(float(diffs.mean()), 4),
                                                  "ci95": [round(float(np.quantile(diffs, .025)), 4),
                                                           round(float(np.quantile(diffs, .975)), 4)]}
    return res


if __name__ == "__main__":
    print(json.dumps(main(), indent=2))
