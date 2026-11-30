"""Export the SCALP2 logistic target-hit models (TRAIN markets only) as plain JSON for the live paper service.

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

    ap = argparse.ArgumentParser()
    ap.add_argument("--paths", required=True)
    ap.add_argument("--selection", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    test_first = json.load(open(a.selection))["test_first_open"]
    train_t, _, _ = s2.dev_markets(a.paths, test_first)
    X, Y = [], {h: [] for h in HORIZONS}
    for m in sc.load(a.paths):
        if m["ticker"] not in train_t or len(m["rows"]) < 100:
            continue                                     # TRAIN markets only
        mk = ev.Market(m)
        for (d, side), f in mk.feat.items():
            if f.get("ask") is None or mk.fill[(d, side)] is None:
                continue
            X.append(s2.vec({**f, **s2.extra_features(mk, d, side)}))
            for h in HORIZONS:
                res = mk.exit(d, side, ("grid", 0.05, 0.10, h), "S0_ALL")
                Y[h].append(1 if res is not None and res[3] == "TARGET" else 0)
    X = np.array(X, dtype=float)
    miss = np.isnan(X).astype(float)
    Z = np.where(np.isnan(X), 0.0, X)
    mu, sd = Z.mean(0), Z.std(0) + 1e-9
    L = np.hstack([(Z - mu) / sd, miss])
    out = {"features": list(s2.FEATS), "target_net": 0.05, "stop_net": 0.10, "train_markets": len(train_t),
           "train_samples": int(len(X)), "models": {}}
    for h in HORIZONS:
        y = np.array(Y[h])
        clf = LogisticRegression(C=0.5, max_iter=2000).fit(L, y)
        model = {"features": list(s2.FEATS), "mu": mu.tolist(), "sd": sd.tolist(), "coef": clf.coef_[0].tolist(),
                 "intercept": float(clf.intercept_[0]), "train_base_rate": float(y.mean())}
        # pure-Python predictor must equal sklearn
        for i in range(0, len(X), max(1, len(X) // 200)):
            px = [None if math.isnan(v) else v for v in X[i]]
            assert abs(predict(model, px) - clf.predict_proba(L[i:i + 1])[0, 1]) < 1e-9
        out["models"][str(h)] = model
    json.dump(out, open(a.out, "w"))
    print(json.dumps({"samples": out["train_samples"], "base_rates": {h: out["models"][h]["train_base_rate"]
                                                                       for h in out["models"]}}))


if __name__ == "__main__":
    main()
