"""Entry-band economics at 180-300 s, development only (r3 fit window, 78/34 chronological split).

Reports, per predeclared executable-entry band, the mean after-fee net of ALL opportunities in the band
(no model) and of a model policy trained per band. Late-favorite (ask >= 0.66 and <=330 s remaining) reported separately.
"""
import math, sys, json
from pathlib import Path
import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor
sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_road90_dev_bid as dev

BANDS = [(0.20, 0.29, "20-29"), (0.30, 0.35, "30-35"), (0.36, 0.45, "36-45"), (0.46, 0.55, "46-55"), (0.56, 0.65, "56-65")]

def boot(vals_by_mk):
    return dev.boot_ci(vals_by_mk)

def summarize(nets, mk, mask):
    idx = np.where(mask)[0]
    if idx.size == 0:
        return {"n": 0}
    per = {}
    for i in idx: per.setdefault(int(mk[i]), []).append(nets[i])
    lo, hi = boot({k: np.array(v) for k, v in per.items()})
    return {"n": int(idx.size), "markets": len(per), "mean_net": round(float(nets[idx].mean()), 4),
            "ci95": [round(lo, 4), round(hi, 4)], "profitable": round(float((nets[idx] > 0).mean()), 3)}

def main():
    src = Path(sys.argv[1]); out = Path(sys.argv[2])
    markets = dev.load(src); n_train = int(math.floor(len(markets) * dev.TRAIN_FRAC))
    res = {"schema": "road90-bands.v1", "status": "DEVELOPMENT_ONLY_NOT_INDEPENDENT", "horizons": {}}
    for h in dev.HORIZONS:
        X, Y, meta = dev.build(markets, h)
        mk = np.array([m[0] for m in meta]); ch, base, ea, xb = Y[:, 0], Y[:, 2], Y[:, 3], Y[:, 4]
        nets = np.array([dev.net_of(ea[i], xb[i]) for i in range(len(X))])
        tr = mk < n_train; te = ~tr; rem = X[:, 10]
        block = {}
        for lo, hi, name in BANDS:
            band = (ea >= lo) & (ea <= hi + 1e-9)
            block[name] = {"all_train": summarize(nets, mk, band & tr), "all_test": summarize(nets, mk, band & te)}
            # per-band model: train on band rows of train markets, threshold chosen on train
            tri = np.where(band & tr)[0]; tei = np.where(band & te)[0]
            if tri.size >= 100 and tei.size:
                m = HistGradientBoostingRegressor(max_iter=100, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=30, random_state=0)
                m.fit(X[tri], ch[tri])
                pn_tr = np.array([dev.net_of(ea[i], base[i] + p) for i, p in zip(tri, m.predict(X[tri]))])
                pn_te = np.array([dev.net_of(ea[i], base[i] + p) for i, p in zip(tei, m.predict(X[tei]))])
                best = None
                for th in [-0.01, 0.0, 0.01, 0.02, 0.03]:
                    s = pn_tr > th
                    if s.sum() >= 30:
                        v = nets[tri[s]].mean()
                        if best is None or v > best[1]: best = (th, v)
                if best:
                    sel = tei[pn_te > best[0]]
                    block[name]["model_policy_test"] = {"threshold_on_train": best[0], **summarize(nets, mk, np.isin(np.arange(len(X)), sel))}
                else:
                    block[name]["model_policy_test"] = {"n": 0, "note": "no train threshold with >=30 trades"}
        late = (ea >= 0.66) & (ea <= 0.99) & (rem < 330)
        block["late_favorite_ask66_99_rem_lt330"] = {"all_test": summarize(nets, mk, late & te), "all_train": summarize(nets, mk, late & tr)}
        block["unconditional_test"] = summarize(nets, mk, te)
        res["horizons"][str(h)] = block
        print(h, json.dumps({b: block[b]["all_test"] for b in ["30-35", "36-45"]}))
    out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print("wrote", out)

if __name__ == "__main__":
    main()
