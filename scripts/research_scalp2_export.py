"""Export a new, development-only SCALP2 logistic target-hit candidate as JSON.

The live predictor (`predict`) is pure Python (no numpy/sklearn on Oracle) and is checked here against sklearn.
"""
import argparse
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

HORIZONS = (30, 60, 120, 240)


def predict(model, x):
    """x: list aligned with model['features'] (None/NaN = missing). Same transform as research_scalp2.logit_X."""
    z = model["intercept"]
    n = len(model["features"])
    for i in range(n):
        v = x[i]
        miss = v is None or (isinstance(v, float) and math.isnan(v))
        val = 0.0 if miss else float(v)
        z += model["coef"][i] * (val - model["mu"][i]) / model["sd"][i]
        z += model["coef"][n + i] * (1.0 if miss else 0.0)
    return 1.0 / (1.0 + math.exp(-max(-35.0, min(35.0, z))))


def main():
    import numpy as np
    from sklearn.linear_model import LogisticRegression
    import research_scalp as sc
    import research_scalp_eval as ev
    import research_scalp2 as s2
    import research_scalp2_entry as entry

    ap = argparse.ArgumentParser()
    ap.add_argument("--paths", required=True)
    ap.add_argument("--selection", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    test_first = json.load(open(a.selection))["test_first_open"]
    train_t, _, _ = s2.dev_markets(a.paths, test_first)
    X, Y = {h: [] for h in HORIZONS}, {h: [] for h in HORIZONS}
    for _, m in s2.development_rows(a.paths, test_first):
        if m["ticker"] not in train_t or len(m["rows"]) < 100:
            continue                                     # TRAIN markets only
        mk = ev.Market(m)
        for (d, side), f in mk.feat.items():
            fill = entry.fill(mk, d, side, sc.LATENCY_S, "ask")
            if fill is None:
                continue
            k, price = fill
            features = s2.vec({**f, **s2.extra_features(mk, d, side)})
            for h in HORIZONS:
                res = entry.exit_result(mk, k, price, side, sc.LATENCY_S, horizon=h)
                label = s2.target_label(res, mk.times[k], h)
                if label is not None:
                    X[h].append(features)
                    Y[h].append(int(label))
    out = {"label_version": "executed-net-within-horizon-v2", "features": list(s2.FEATS),
           "target_net": s2.T_NET, "stop_net": s2.S_NET, "train_markets": len(train_t), "models": {}}
    for h in HORIZONS:
        y = np.array(Y[h])
        if len(np.unique(y)) != 2:
            raise ValueError(f"need both resolved training target classes at {h} seconds")
        matrix = np.array(X[h], dtype=float)
        miss = np.isnan(matrix).astype(float)
        Z = np.where(np.isnan(matrix), 0.0, matrix)
        mu, sd = Z.mean(0), Z.std(0) + 1e-9
        L = np.hstack([(Z - mu) / sd, miss])
        clf = LogisticRegression(C=0.5, max_iter=2000).fit(L, y)
        model = {"features": list(s2.FEATS), "mu": mu.tolist(), "sd": sd.tolist(), "coef": clf.coef_[0].tolist(),
                 "intercept": float(clf.intercept_[0]), "train_samples": len(y), "train_base_rate": float(y.mean())}
        # pure-Python predictor must equal sklearn
        for i in range(0, len(matrix), max(1, len(matrix) // 200)):
            px = [None if math.isnan(v) else v for v in matrix[i]]
            assert abs(predict(model, px) - clf.predict_proba(L[i:i + 1])[0, 1]) < 1e-9
        out["models"][str(h)] = model
    with open(a.out, "x") as handle:
        json.dump(out, handle, allow_nan=False)
    print(json.dumps({h: {"samples": model["train_samples"], "base_rate": model["train_base_rate"]}
                      for h, model in out["models"].items()}))


if __name__ == "__main__":
    main()
