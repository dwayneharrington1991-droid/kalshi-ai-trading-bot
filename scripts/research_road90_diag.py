"""Diagnostics for a suspicious development policy (development only, fit window)."""
import json, math, sys
from pathlib import Path
import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor
sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_road90_dev_bid as dev
import research_road90_ablation as ab

src = Path(sys.argv[1]); h = int(sys.argv[2]); groups = sys.argv[3].split(",")
markets = dev.load(src); n_train = int(math.floor(len(markets) * dev.TRAIN_FRAC))
X, Y, meta = dev.build(markets, h)
mk = np.array([m[0] for m in meta]); tt = np.array([m[3] for m in meta])
tr = np.where(mk < n_train)[0]; te = np.where(mk >= n_train)[0]
ch, base, ea, xb = Y[:, 0], Y[:, 2], Y[:, 3], Y[:, 4]
nets = np.array([dev.net_of(ea[i], xb[i]) for i in range(len(X))])
cols = ab.columns(groups, X.shape[1])
m = HistGradientBoostingRegressor(max_iter=150, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=40, random_state=0)
m.fit(X[tr][:, cols], ch[tr])
xh_tr = base[tr] + m.predict(X[tr][:, cols]); xh_te = base[te] + m.predict(X[te][:, cols])
net_tr = np.array([dev.net_of(ea[i], x) for i, x in zip(tr, xh_tr)])
th = max([-0.02,-0.01,0,0.01,0.02,0.03,0.04,0.05], key=lambda t: (np.mean(nets[tr[net_tr > t]]) if (net_tr > t).sum() >= 30 else -9))
net_te = np.array([dev.net_of(ea[i], x) for i, x in zip(te, xh_te)])
sel = te[net_te > th]
print("threshold", th, "trades", sel.size)
bm = np.bincount(mk[sel], weights=nets[sel], minlength=200); print("by market: top-3 share of total net", round(float(np.sort(bm)[-3:].sum() / max(bm.sum(),1e-9)),3), "total", round(float(bm.sum()),3))
per = {}
for i in sel: per.setdefault(int(mk[i]), []).append(nets[i])
print("markets with trades", len(per), "mean net per market (median)", round(float(np.median([np.mean(v) for v in per.values()])),4))
# stability: first half vs second half of test markets
half = np.median(np.unique(mk[te]))
for name, s in [("early test markets", sel[mk[sel] < half]), ("late test markets", sel[mk[sel] >= half])]:
    print(name, s.size, round(float(nets[s].mean()),4) if s.size else None)
# quote age and time remaining of selected trades vs all test opportunities
qa = X[:, 11]
print("quote_age selected mean", round(float(qa[sel].mean()),3), "all test mean", round(float(qa[te].mean()),3))
print("time remaining selected mean", round(float(X[sel,10].mean()),1), "all test", round(float(X[te,10].mean()),1))
# entry band and price of selected trades
print("entry ask selected mean", round(float(ea[sel].mean()),3), "all test", round(float(ea[te].mean()),3))
# quote-age effect across all test opportunities (no model)
for lo,hi in [(0,0.2),(0.2,0.5),(0.5,1.0),(1.0,99)]:
    s = te[(qa[te]>=lo)&(qa[te]<hi)]
    print("quote_age", lo, hi, "n", s.size, "mean net all-entries", round(float(nets[s].mean()),4) if s.size else None, "mean future bid change", round(float(ch[s].mean()),4) if s.size else None)
