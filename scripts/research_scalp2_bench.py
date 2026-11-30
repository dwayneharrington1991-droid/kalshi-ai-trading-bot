"""SCALP2-G: target-hit prediction, KALSHI-ONLY inputs vs FULL inputs (development markets only; SCALP1 TEST never
read). Labels: research_scalp2.target_label (executed bid after latency, net of both fees, inside the horizon)."""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_scalp as sc  # noqa: E402
import research_scalp_eval as ev  # noqa: E402
import research_scalp2 as s2  # noqa: E402
import research_scalp2_entry as execution  # noqa: E402

KALSHI_ONLY = ("ask", "spread", "elapsed", "secs_left", "cmom5", "cmom15", "cmom60", "ask_chg5", "qmom30", "touch_imb")
GRID = 30.0


def main():
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import brier_score_loss, roc_auc_score
    ap = argparse.ArgumentParser()
    ap.add_argument("--paths", required=True)
    ap.add_argument("--selection", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    test_first = json.load(open(a.selection))["test_first_open"]
    train_t, val_t, _ = s2.dev_markets(a.paths, test_first)
    rows = {"train": [], "validation": []}
    for _, m in s2.development_rows(a.paths, test_first):
        if m["ticker"] not in train_t and m["ticker"] not in val_t:
            continue                                     # SCALP1 TEST (and anything else) never processed
        if len(m["rows"]) < 100:
            continue
        part = "train" if m["ticker"] in train_t else "validation"
        mk = ev.Market(m)
        for (d, side), f in mk.feat.items():
            if d % GRID:
                continue
            fill = execution.fill(mk, d, side, sc.LATENCY_S, "ask")
            if fill is None:
                continue
            k, price = fill
            fill_time = mk.times[k]
            lab = {}
            for h in s2.HORIZONS:
                result = execution.exit_result(mk, k, price, side, sc.LATENCY_S, horizon=h)
                lab[h] = s2.target_label(result, fill_time, h)
            rows[part].append((m["ticker"], s2.vec({**f, **s2.extra_features(mk, d, side)}), lab))
    idx_k = [s2.FEATS.index(k) for k in KALSHI_ONLY]

    def prep(X, cols, mu=None, sd=None):
        X = X[:, cols]
        miss = np.isnan(X).astype(float)
        Z = np.where(np.isnan(X), 0.0, X)
        if mu is None:
            mu, sd = Z.mean(0), Z.std(0) + 1e-9
        return np.hstack([(Z - mu) / sd, miss]), mu, sd

    out = {"train_markets": len(train_t), "validation_markets": len(val_t), "kalshi_only_inputs": KALSHI_ONLY,
           "label_version": "executed-net-within-horizon-v2", "horizons": {}}
    rng = np.random.default_rng(3)
    for h in s2.HORIZONS:
        tr = [(tk, x, l[h]) for tk, x, l in rows["train"] if l[h] is not None]
        va = [(tk, x, l[h]) for tk, x, l in rows["validation"] if l[h] is not None]
        Xtr = np.array([x for _, x, _ in tr], dtype=float)
        ytr = np.array([int(y) for *_, y in tr])
        Xva = np.array([x for _, x, _ in va], dtype=float)
        yva = np.array([int(y) for *_, y in va])
        gva = np.array([tk for tk, _, _ in va])
        res = {"train": int(len(ytr)), "validation": int(len(yva)),
               "base_rate_validation": float(yva.mean()) if len(yva) else None}
        if len(np.unique(ytr)) != 2 or not len(yva):
            out["horizons"][str(h)] = {**res, "status": "INSUFFICIENT_OUTCOMES"}
            continue
        two_classes = len(np.unique(yva)) == 2
        preds = {}
        for name, cols in (("kalshi_only", idx_k), ("full", list(range(len(s2.FEATS))))):
            Ltr, mu, sd = prep(Xtr, cols)
            Lva, _, _ = prep(Xva, cols, mu, sd)
            preds[name + "_logistic"] = LogisticRegression(C=0.5, max_iter=2000).fit(Ltr, ytr).predict_proba(Lva)[:, 1]
            preds[name + "_hgb"] = HistGradientBoostingClassifier(
                max_iter=200, learning_rate=0.05, max_leaf_nodes=15, l2_regularization=1.0, random_state=0).fit(
                Xtr[:, cols], ytr).predict_proba(Xva[:, cols])[:, 1]
        for k, p in preds.items():
            res[k] = {"auc": float(roc_auc_score(yva, p)) if two_classes else None,
                      "brier": float(brier_score_loss(yva, p)),
                      "calibration": s2.calibration_deciles(p, yva)}
        markets = np.unique(gva)
        pos = {mkt: np.where(gva == mkt)[0] for mkt in markets}
        for fam in ("logistic", "hgb"):
            diffs = []
            for _ in range(400 if len(markets) >= 2 and two_classes else 0):
                sel = np.concatenate([pos[mkt] for mkt in rng.choice(markets, len(markets))])
                if 0 < yva[sel].sum() < len(sel):
                    diffs.append(roc_auc_score(yva[sel], preds["full_" + fam][sel])
                                 - roc_auc_score(yva[sel], preds["kalshi_only_" + fam][sel]))
            res[f"auc_full_minus_kalshi_only_{fam}"] = {
                "mean": float(np.mean(diffs)) if diffs else None,
                "ci95": [float(c) for c in np.percentile(diffs, (2.5, 97.5))] if diffs else None,
                "usable_bootstrap_draws": len(diffs),
            }
        out["horizons"][str(h)] = res
    with open(a.out, "x") as report:
        json.dump(out, report, indent=1, allow_nan=False)


if __name__ == "__main__":
    main()
