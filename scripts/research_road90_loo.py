"""Leave-one-family-out and single-family ablation at fixed horizons (development only, fit window)."""
import json
import math
import sys
from pathlib import Path

import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_road90_dev_bid as dev  # noqa: E402
import research_road90_ablation as ab  # noqa: E402

FAMILIES = [g for g in ab.GROUPS]


def run(markets, n_train, h):
    X, Y, meta = dev.build(markets, h)
    mk = np.array([m[0] for m in meta])
    tr = np.where(mk < n_train)[0]
    te = np.where(mk >= n_train)[0]
    ch, base, ea, xb = Y[:, 0], Y[:, 2], Y[:, 3], Y[:, 4]
    nets = np.array([dev.net_of(ea[i], xb[i]) for i in range(len(X))])
    out = {}
    variants = {"all": FAMILIES}
    for f in FAMILIES:
        variants[f"without_{f}"] = [g for g in FAMILIES if g != f]
        variants[f"only_{f}"] = [f]
    for name, groups in variants.items():
        cols = ab.columns(groups, X.shape[1])
        m = HistGradientBoostingRegressor(max_iter=150, learning_rate=0.05, max_leaf_nodes=15,
                                          min_samples_leaf=40, random_state=0)
        m.fit(X[tr][:, cols], ch[tr])
        xh_tr = base[tr] + m.predict(X[tr][:, cols])
        xh_te = base[te] + m.predict(X[te][:, cols])
        net_tr = np.array([dev.net_of(ea[i], x) for i, x in zip(tr, xh_tr)])
        best = None
        for th in [-0.02, -0.01, 0.0, 0.01, 0.02, 0.03, 0.04, 0.05]:
            sel = tr[net_tr > th]
            if sel.size < 30:
                continue
            mn = np.mean(nets[sel])
            if best is None or mn > best[1]:
                best = (th, mn)
        th = best[0] if best else None
        net_te = np.array([dev.net_of(ea[i], x) for i, x in zip(te, xh_te)])
        sel = te[net_te > th] if th is not None else np.array([], dtype=int)
        pol = ab.policy_eval(nets[sel], mk[sel]) if sel.size else {"trades": 0}
        out[name] = {"mae": round(float(np.mean(np.abs(xh_te - xb[te]))), 5), "threshold": th, "policy": pol}
        print(h, name, json.dumps(out[name]))
    return out


def main():
    src, out_path = Path(sys.argv[1]), Path(sys.argv[2])
    markets = dev.load(src)
    n_train = int(math.floor(len(markets) * dev.TRAIN_FRAC))
    res = {"schema": "road90-loo.v1", "status": "DEVELOPMENT_ONLY_NOT_INDEPENDENT", "horizons": {}}
    for h in [180, 300]:
        res["horizons"][str(h)] = run(markets, n_train, h)
    out_path.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print("wrote", out_path)


if __name__ == "__main__":
    main()
