"""ROAD TO 90 development: supervised large-movement target-hit classifier (fit window, development only).

Label: executable bid reaches entry_ask + d at any point in the window (causal: uses only quotes after the
entry row, within the horizon). Features: causal, at the decision time (same family as dev.build).
Selection: 5 time-blocked folds inside the TRAIN markets give out-of-fold probabilities; the probability threshold
is chosen on those OOF predictions to maximise end-of-window after-fee expectancy (min 30 selected).
Test: the 34 chronological test markets, evaluated once with the frozen threshold.
Caveat: these 34 markets have been examined before in this study; this run is development evidence only.
"""
import json
import math
import sys
from pathlib import Path

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score, brier_score_loss

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_road90_dev_bid as dev  # noqa: E402
import research_road90_targets as tg  # noqa: E402

BANDS = {"30-35": (0.30, 0.35), "36-45": (0.36, 0.45)}
TARGETS = [0.20, 0.30]
HORIZONS = [180, 300]
THRESH = [0.3, 0.4, 0.5, 0.6, 0.7, 0.8]


def clf():
    return HistGradientBoostingClassifier(max_iter=120, learning_rate=0.05, max_leaf_nodes=15,
                                          min_samples_leaf=40, random_state=0)


def run_cell(X, mk, ea, xb, mx, n_train, band, d, h):
    lo, hi = BANDS[band]
    in_band = (ea >= lo - 1e-9) & (ea <= hi + 1e-9)
    tgt = np.minimum(ea + d, 0.99)
    y = (mx >= tgt - 1e-9).astype(int)
    ne = tg.net_v(ea, xb)
    tr_idx = np.where(in_band & (mk < n_train))[0]
    te_idx = np.where(in_band & (mk >= n_train))[0]
    res = {"band": band, "target_plus_c": int(round(d * 100)), "horizon_s": h,
           "train_n": int(tr_idx.size), "test_n": int(te_idx.size),
           "test_base_hit_rate": round(float(y[te_idx].mean()), 4) if te_idx.size else None,
           "test_unfiltered_mean_net": round(float(ne[te_idx].mean()), 4) if te_idx.size else None}
    if tr_idx.size < 150 or te_idx.size < 10 or y[tr_idx].min() == y[tr_idx].max():
        res["status"] = "INSUFFICIENT_SAMPLES"
        return res
    # time-blocked OOF on train markets
    tr_mk = mk[tr_idx]
    uniq = np.unique(tr_mk)
    folds = np.array_split(uniq, 5)
    oof = np.full(tr_idx.size, np.nan)
    for f in folds:
        te_m = np.isin(tr_mk, f)
        fit_i = tr_idx[~te_m]
        if fit_i.size < 50 or y[fit_i].min() == y[fit_i].max():
            continue
        c = clf().fit(X[fit_i], y[fit_i])
        oof[te_m] = c.predict_proba(X[tr_idx[te_m]])[:, 1]
    ok = ~np.isnan(oof)
    best = None
    for th in THRESH:
        s = ok & (oof >= th)
        if s.sum() >= 30:
            v = ne[tr_idx[s]].mean()
            if best is None or v > best[1]:
                best = (th, v, int(s.sum()))
    res["oof_auc_train"] = round(float(roc_auc_score(y[tr_idx][ok], oof[ok])), 4) if ok.sum() > 10 and len(set(y[tr_idx][ok])) > 1 else None
    if best is None:
        res["status"] = "NO_THRESHOLD_WITH_30_OOF_TRADES"
        return res
    th = best[0]
    final = clf().fit(X[tr_idx], y[tr_idx])
    p_te = final.predict_proba(X[te_idx])[:, 1]
    sel = te_idx[p_te >= th]
    res.update({
        "status": "OK",
        "frozen_threshold": th,
        "oof_selected_train_n": best[2],
        "oof_selected_train_mean_net": round(float(best[1]), 4),
        "test_auc": round(float(roc_auc_score(y[te_idx], p_te)), 4) if len(set(y[te_idx])) > 1 else None,
        "test_brier": round(float(brier_score_loss(y[te_idx], p_te)), 4),
        "test_mean_predicted": round(float(p_te.mean()), 4),
        "test_observed": round(float(y[te_idx].mean()), 4),
        "test_selected_n": int(sel.size),
        "test_selected_markets": int(len(set(mk[sel]))) if sel.size else 0,
        "test_selected_hit_rate": round(float(y[sel].mean()), 4) if sel.size else None,
        "test_selected_mean_net_end_exit": round(float(ne[sel].mean()), 4) if sel.size else None,
        "test_selected_profitable": round(float((ne[sel] > 0).mean()), 4) if sel.size else None,
        "test_selected_avg_win": round(float(ne[sel][ne[sel] > 0].mean()), 4) if sel.size and (ne[sel] > 0).any() else None,
        "test_selected_avg_loss": round(float(ne[sel][ne[sel] <= 0].mean()), 4) if sel.size and (ne[sel] <= 0).any() else None,
    })
    return res


def main():
    src, outp = Path(sys.argv[1]), Path(sys.argv[2])
    markets = dev.load(src); n_train = int(math.floor(len(markets) * dev.TRAIN_FRAC))
    out = {"schema": "road90-supervised.v1", "status": "DEVELOPMENT_ONLY_NOT_INDEPENDENT",
           "split": {"train_markets": n_train, "test_markets": len(markets) - n_train}, "cells": []}
    for h in HORIZONS:
        X, meta, ea, xb, mx, tt = tg.build_extended(markets, h)
        mk = meta[:, 0].astype(int)
        for band in BANDS:
            for d in TARGETS:
                r = run_cell(X, mk, ea, xb, mx, n_train, band, d, h)
                out["cells"].append(r)
                print(h, band, f"+{int(d*100)}", r.get("status"), r.get("test_selected_n"),
                      r.get("test_selected_mean_net_end_exit"), r.get("test_auc"), flush=True)
    outp.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("wrote", outp)


if __name__ == "__main__":
    main()
