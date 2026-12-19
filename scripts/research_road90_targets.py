"""ROAD TO 90 development: expanded large-movement target study (fit window, development only).

For each opportunity (side, decision time) at horizon h in {180..300}:
  entry  = executable ask after a 5 s manual delay (ea)
  target = ea + d for d in {5,10,...,40} cents (cap at 0.99)
  hit    = max executable bid within the window (entry+1 .. exit) >= target  (ANY-TIME hit)
  end    = executable bid at the end of the window
Two exit rules, reported separately:
  end-exit    : sell at the end-of-window bid (no fill assumption)
  target-exit : sell at the target price the first time it is reached (OPTIMISTIC: assumes the resting sell
                fills at the target; this is an upper bound, not an execution result)
Fees: ceil(0.07 p (1-p)) per contract on entry and on exit. Chronological 78/34 split; a policy per (band, target,
horizon) is trained on train markets only and evaluated once on test markets. Multiple comparisons are reported
(Holm-adjusted p for the test mean vs zero) across all cells. Development only; not independent validation.
"""
import json
import math
import sys
from pathlib import Path

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from scipy.stats import norm

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_road90_dev_bid as dev  # noqa: E402

BANDS = [(0.20, 0.29, "20-29"), (0.30, 0.35, "30-35"), (0.36, 0.45, "36-45"),
         (0.46, 0.55, "46-55"), (0.56, 0.65, "56-65")]
DELTAS = [0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.35, 0.40]
NAMED = [(0.30, 0.55), (0.30, 0.65), (0.35, 0.45), (0.35, 0.55), (0.35, 0.65), (0.35, 0.75),
         (0.40, 0.65), (0.40, 0.75), (0.45, 0.65), (0.45, 0.75), (0.45, 0.85)]


def build_extended(markets, h):
    """Same features and decision grid as dev.build, plus window max bid and end bid for each row."""
    X, meta, ea_l, xb_l, mx_l, tt_l = [], [], [], [], [], []
    for mk_no, m in enumerate(markets):
        rows, idx = m["rows"], m["idx"]
        ts = rows[:, 0]
        micro_cols = [c for c in idx if c.startswith("micro_")]
        for side, (bc, ac, bsc, asc, flag) in dev.SIDES.items():
            b = rows[:, idx[bc]]; a = rows[:, idx[ac]]
            bs = rows[:, idx[bsc]]; as_ = rows[:, idx[asc]]
            t = 30.0
            while t + dev.DELAY + h <= dev.CLOSE:
                i0 = dev.last_le(ts, t); ie = dev.last_le(ts, t + dev.DELAY); ix = dev.last_le(ts, t + dev.DELAY + h)
                if min(i0, ie, ix) < 0 or t - ts[i0] > dev.STALE or (t + dev.DELAY) - ts[ie] > dev.STALE \
                        or (t + dev.DELAY + h) - ts[ix] > dev.STALE:
                    t += dev.STEP; continue
                ea, xb = a[ie], b[ix]
                if not np.isfinite([ea, xb]).all() or ea <= 0 or xb <= 0 or ix <= ie:
                    t += dev.STEP; continue
                win = b[ie + 1:ix + 1]
                i60 = dev.last_le(ts, t - 60.0); i180 = dev.last_le(ts, t - 180.0)
                mom60 = b[i0] - b[i60] if i60 >= 0 else 0.0
                mom180 = b[i0] - b[i180] if i180 >= 0 else 0.0
                ref = rows[i0, idx["ref"]]; strike = rows[i0, idx["strike"]]
                dist = (ref - strike) / strike if strike else 0.0
                feats = [flag, b[i0], a[i0], a[i0] - b[i0], (a[i0] + b[i0]) / 2,
                         math.log1p(max(bs[i0], 0)), math.log1p(max(as_[i0], 0)), mom60, mom180, dist,
                         dev.CLOSE - t, rows[i0, idx["quote_age"]]] + \
                        [float(np.nan_to_num(rows[i0, idx[c]])) for c in micro_cols]
                X.append(feats); meta.append((mk_no, m["ticker"], side, t))
                ea_l.append(ea); xb_l.append(xb); mx_l.append(win.max())
                hit_idx = np.where(win >= ea + 1e-9)[0]
                tt_l.append(float(ts[ie + 1 + hit_idx[0]] - (t + dev.DELAY)) if hit_idx.size else np.nan)
                t += dev.STEP
    return (np.array(X, float), np.array(meta, dtype=object), np.array(ea_l), np.array(xb_l),
            np.array(mx_l), np.array(tt_l))


def fee_v(p):
    return np.ceil(0.07 * p * (1 - p) * 100 - 1e-9) / 100


def net_v(ea, xb):
    return xb - ea - fee_v(ea) - fee_v(xb)


def holm(pvals):
    order = np.argsort(pvals); m = len(pvals); adj = np.empty(m)
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, (m - rank) * pvals[i]); adj[i] = min(1.0, running)
    return adj


def cell(mask, nets_end, nets_tgt, hit, mk):
    idx = np.where(mask)[0]
    if idx.size == 0:
        return {"n": 0}
    per = {}
    for i in idx:
        per.setdefault(int(mk[i]), []).append(i)
    return {"n": int(idx.size), "markets": len(per),
            "target_hit_pct": round(100 * float(hit[idx].mean()), 2),
            "profitable_end_exit_pct": round(100 * float((nets_end[idx] > 0).mean()), 2),
            "mean_net_end_exit": round(float(nets_end[idx].mean()), 4),
            "mean_net_target_exit_optimistic": round(float(nets_tgt[idx].mean()), 4),
            "avg_winner_end_exit": round(float(nets_end[idx][nets_end[idx] > 0].mean()), 4) if (nets_end[idx] > 0).any() else None,
            "avg_loser_end_exit": round(float(nets_end[idx][nets_end[idx] <= 0].mean()), 4) if (nets_end[idx] <= 0).any() else None}


def run(markets, n_train, h):
    X, meta, ea, xb, mx, tt = build_extended(markets, h)
    mk = meta[:, 0].astype(int)
    tr = mk < n_train; te = ~tr
    out = {"horizon_s": h, "rows": int(len(X)), "train_rows": int(tr.sum()), "test_rows": int(te.sum()),
           "cells": {}, "policies": {}}
    pvals = []; keys = []
    for lo, hi, bname in BANDS:
        in_band = (ea >= lo - 1e-9) & (ea <= hi + 1e-9)
        for d in DELTAS:
            tgt = np.minimum(ea + d, 0.99)
            hit = (mx >= tgt - 1e-9).astype(float)
            nets_end = net_v(ea, xb)
            nets_tgt = np.where(hit > 0, net_v(ea, tgt), nets_end)
            key = f"{bname}|+{int(round(d*100))}c"
            out["cells"][key] = {"test": cell(in_band & te, nets_end, nets_tgt, hit, mk),
                                 "train": cell(in_band & tr, nets_end, nets_tgt, hit, mk)}
            t_nets = nets_end[in_band & te]
            if t_nets.size > 2:
                se = t_nets.std(ddof=1) / math.sqrt(t_nets.size)
                z = t_nets.mean() / se if se > 0 else 0.0
                pvals.append(2 * (1 - norm.cdf(abs(z)))); keys.append(key)
            # per-(band,target) hit-probability model, threshold on train
            tri = np.where(in_band & tr)[0]; tei = np.where(in_band & te)[0]
            if tri.size >= 150 and tei.size and 0 < hit[tri].mean() < 1:
                clf = HistGradientBoostingClassifier(max_iter=100, learning_rate=0.05, max_leaf_nodes=15,
                                                     min_samples_leaf=40, random_state=0)
                clf.fit(X[tri], hit[tri])
                p_tr = clf.predict_proba(X[tri])[:, 1]; p_te = clf.predict_proba(X[tei])[:, 1]
                best = None
                for th in [0.5, 0.6, 0.7, 0.8]:
                    s = tri[p_tr >= th]
                    if s.size >= 30:
                        v = nets_end[s].mean()
                        if best is None or v > best[1]:
                            best = (th, v)
                if best:
                    sel = tei[p_te >= best[0]]
                    out["policies"][key] = {"prob_threshold_on_train": best[0],
                                            "brier_test": round(float(np.mean((p_te - hit[tei]) ** 2)), 4),
                                            "base_rate_test": round(float(hit[tei].mean()), 4),
                                            "selected": cell(np.isin(np.arange(len(X)), sel), nets_end, nets_tgt, hit, mk)}
    if pvals:
        adj = holm(np.array(pvals))
        out["holm_adjusted_p_test_mean_vs_zero"] = {k: round(float(a), 4) for k, a in zip(keys, adj)}
        out["n_comparisons"] = len(pvals)
    named = {}
    for lo, hi in NAMED:
        tgt = np.minimum(hi, 0.99)
        hit = (mx >= tgt - 1e-9).astype(float)
        sel = te & (np.abs(ea - lo) <= 0.005)
        ne = net_v(ea, xb)
        nt = np.where(hit > 0, net_v(ea, tgt), ne)
        named[f"{int(lo*100)}->{int(hi*100)}c"] = cell(sel, ne, nt, hit, mk)
    out["named_pairs_test"] = named
    return out


def main():
    src, outp = Path(sys.argv[1]), Path(sys.argv[2])
    markets = dev.load(src); n_train = int(math.floor(len(markets) * dev.TRAIN_FRAC))
    res = {"schema": "road90-targets.v1", "status": "DEVELOPMENT_ONLY_NOT_INDEPENDENT", "source": src.name,
           "split": {"train_markets": n_train, "test_markets": len(markets) - n_train}, "horizons": {}}
    for h in dev.HORIZONS:
        res["horizons"][str(h)] = run(markets, n_train, h)
        print("done", h, "cells", len(res["horizons"][str(h)]["cells"]), flush=True)
    outp.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print("wrote", outp)


if __name__ == "__main__":
    main()
