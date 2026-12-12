"""ROAD TO 90 development experiment: executable Kalshi bid forecasting at 180-300 s.

DEVELOPMENT ONLY. Input: the r3 FIT export (2026-12-08 00:00Z - 2026-12-09 04:00Z), already used for the
frozen r3 bid models. Reusing it here is a separately registered development study; it is NOT independent
validation. The prospective window (2026-12-10 10:00Z onward) and the calibration export are not read.

Chronological split by market open time: first 70% of markets train, last 30% test (no market straddles).
Labels: executable prices from the Kalshi quote stream with a 5 s manual reaction delay, Kalshi fee
ceil(0.07*p*(1-p)) charged on entry and exit, exit at the executable bid h seconds after entry.
"""
import gzip
import json
import math
import sys
from pathlib import Path

import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor, HistGradientBoostingClassifier
from sklearn.linear_model import Ridge, LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline

DELAY = 5.0            # manual reaction delay, seconds
HORIZONS = [180, 210, 240, 270, 300]
STEP = 15.0            # decision grid, seconds
STALE = 10.0           # max quote age accepted, seconds
TARGET = 0.03          # target-hit threshold above executable entry ask (dollars)
CLOSE = 899.0          # last second of a 15-minute market
TRAIN_FRAC = 0.70
MICRO_COLS = []
SIDES = {"UP": ("ub", "ua", "ubs", "uas", 1.0), "DOWN": ("db", "da", "dbs", "das", 0.0)}


def fee(p):
    return math.ceil(0.07 * p * (1 - p) * 100 - 1e-12) / 100


def load(path):
    markets = []
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            m = json.loads(line)
            cols = m["cols"]
            idx = {c: i for i, c in enumerate(cols)}
            rows = np.array(m["rows"], dtype=float)
            rows = rows[np.argsort(rows[:, 0])]
            markets.append({"ticker": m["ticker"], "opens": m["opens_at"], "rows": rows, "idx": idx})
    markets.sort(key=lambda m: m["opens"])
    return markets


def last_le(ts, x):
    return int(np.searchsorted(ts, x, side="right") - 1)


def build(markets, horizon):
    X, Y, meta = [], [], []
    for mk_no, m in enumerate(markets):
        rows, idx = m["rows"], m["idx"]
        ts = rows[:, 0]
        micro_cols = [c for c in idx if c.startswith("micro_")]
        global MICRO_COLS
        MICRO_COLS = micro_cols
        for side, (bc, ac, bsc, asc, flag) in SIDES.items():
            b = rows[:, idx[bc]]
            a = rows[:, idx[ac]]
            bs = rows[:, idx[bsc]]
            as_ = rows[:, idx[asc]]
            t = 30.0
            while t + DELAY + horizon <= CLOSE:
                i0 = last_le(ts, t)
                ie = last_le(ts, t + DELAY)
                ix = last_le(ts, t + DELAY + horizon)
                if i0 < 0 or ie < 0 or ix < 0:
                    t += STEP
                    continue
                if t - ts[i0] > STALE or (t + DELAY) - ts[ie] > STALE or (t + DELAY + horizon) - ts[ix] > STALE:
                    t += STEP
                    continue
                i60 = last_le(ts, t - 60.0)
                i180 = last_le(ts, t - 180.0)
                base = b[ie]                      # persistence: executable bid at entry time
                ea = a[ie]                        # executable entry ask
                xb = b[ix]                        # executable exit bid at horizon
                if not all(np.isfinite([base, ea, xb])) or ea <= 0 or xb <= 0:
                    t += STEP
                    continue
                hit = bool(np.any(b[ie + 1:ix + 1] >= ea + TARGET)) if ix > ie else False
                mom60 = b[i0] - b[i60] if i60 >= 0 else 0.0
                mom180 = b[i0] - b[i180] if i180 >= 0 else 0.0
                ref = rows[i0, idx["ref"]]
                strike = rows[i0, idx["strike"]]
                dist = (ref - strike) / strike if strike else 0.0
                feats = [
                    flag, b[i0], a[i0], a[i0] - b[i0], (a[i0] + b[i0]) / 2,
                    math.log1p(max(bs[i0], 0)), math.log1p(max(as_[i0], 0)),
                    mom60, mom180, dist, CLOSE - t, rows[i0, idx["quote_age"]],
                ] + [float(np.nan_to_num(rows[i0, idx[c]])) for c in micro_cols]
                X.append(feats)
                Y.append([xb - base, hit, base, ea, xb])
                meta.append((mk_no, m["ticker"], side, t))
                t += STEP
    return np.array(X, dtype=float), np.array(Y, dtype=float), meta


def net_of(ea, xb):
    return xb - ea - fee(ea) - fee(xb)


def boot_ci(values_by_market, n=1000, seed=0):
    rng = np.random.default_rng(seed)
    keys = list(values_by_market)
    if not keys:
        return None, None
    means = []
    for _ in range(n):
        pick = rng.choice(len(keys), size=len(keys), replace=True)
        vals = np.concatenate([values_by_market[keys[i]] for i in pick])
        if vals.size:
            means.append(vals.mean())
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def run_horizon(markets, h, n_markets_train):
    X, Y, meta = build(markets, h)
    if len(X) == 0:
        return {"horizon": h, "status": "NO_SAMPLES"}
    mk = np.array([m[0] for m in meta])
    train = mk < n_markets_train
    test = ~train
    ch, hit, base, ea, xb = Y[:, 0], Y[:, 1].astype(int), Y[:, 2], Y[:, 3], Y[:, 4]

    ridge = make_pipeline(StandardScaler(), Ridge(alpha=1.0))
    ridge.fit(X[train], ch[train])
    hgb = HistGradientBoostingRegressor(max_iter=150, learning_rate=0.05, max_leaf_nodes=15,
                                        min_samples_leaf=40, random_state=0)
    hgb.fit(X[train], ch[train])
    clf = HistGradientBoostingClassifier(max_iter=150, learning_rate=0.05, max_leaf_nodes=15,
                                         min_samples_leaf=40, random_state=0)
    clf.fit(X[train], hit[train])
    logit = make_pipeline(StandardScaler(), LogisticRegression(max_iter=500))
    logit.fit(X[train], hit[train])

    pred_r = base[test] + ridge.predict(X[test])
    pred_h = base[test] + hgb.predict(X[test])
    mom_pred = base[test] + np.clip(X[test][:, 7] * h / 60.0, -0.2, 0.2)

    def mae(p):
        return float(np.mean(np.abs(p - xb[test])))

    per_mk = {}
    e_p = np.abs(base[test] - xb[test])
    e_h = np.abs(pred_h - xb[test])
    for mkid, d in zip(mk[test], e_h - e_p):
        per_mk.setdefault(int(mkid), []).append(d)
    diff_ci = boot_ci({k: np.array(v) for k, v in per_mk.items()})

    p_hit = clf.predict_proba(X[test])[:, 1]
    p_hit_log = logit.predict_proba(X[test])[:, 1]
    brier = float(np.mean((p_hit - hit[test]) ** 2))
    brier_base = float(np.mean((hit[train].mean() - hit[test]) ** 2))

    # Policy: enter when the model's predicted net return (after fees) exceeds a threshold chosen on train.
    tr_idx = np.where(train)[0]
    xh_train = base[tr_idx] + hgb.predict(X[tr_idx])
    pred_net_all = np.array([net_of(ea[i], xh) for i, xh in zip(tr_idx, xh_train)])
    best = None
    for th in [-0.02, -0.01, 0.0, 0.01, 0.02, 0.03]:
        sel = tr_idx[pred_net_all > th]
        if len(sel) < 30:
            continue
        mean_net = np.mean([net_of(ea[i], xb[i]) for i in sel])
        if best is None or mean_net > best[1]:
            best = (th, mean_net, len(sel))
    th = best[0] if best else None
    test_idx = np.where(test)[0]
    xh_test = base[test_idx] + hgb.predict(X[test_idx])
    pred_net_test = np.array([net_of(ea[i], xh) for i, xh in zip(test_idx, xh_test)])
    nets_all = np.array([net_of(ea[i], xb[i]) for i in test_idx])
    policies = {"unconditional": nets_all}
    if th is not None:
        sel = pred_net_test > th
        policies["model_threshold"] = nets_all[sel]
        policies["model_threshold_markets"] = None
    out_policy = {}
    for name in ["unconditional", "model_threshold"]:
        v = policies.get(name)
        if v is None:
            continue
        keys_by_mk = {}
        if name == "unconditional":
            sel_ids = test_idx
        else:
            sel_ids = test_idx[pred_net_test > th]
        for i in sel_ids:
            keys_by_mk.setdefault(int(mk[i]), []).append(net_of(ea[i], xb[i]))
        arr = np.array([x for vals in keys_by_mk.values() for x in vals]) if keys_by_mk else np.array([])
        lo, hi = boot_ci({k: np.array(v2) for k, v2 in keys_by_mk.items()}) if keys_by_mk else (None, None)
        wins = arr[arr > 0]
        losses = arr[arr <= 0]
        out_policy[name] = {
            "trades": int(arr.size),
            "markets": len(keys_by_mk),
            "coverage_of_test_opportunities": round(arr.size / max(len(test_idx), 1), 4),
            "mean_net_per_contract_dollars": round(float(arr.mean()), 4) if arr.size else None,
            "net_ci95_market_bootstrap": [round(lo, 4), round(hi, 4)] if lo is not None else None,
            "profitable_fraction": round(float((arr > 0).mean()), 4) if arr.size else None,
            "avg_win": round(float(wins.mean()), 4) if wins.size else None,
            "avg_loss": round(float(losses.mean()), 4) if losses.size else None,
        }

    return {
        "horizon_s": h,
        "status": "DEVELOPMENT_ONLY_NOT_INDEPENDENT",
        "train_samples": int(train.sum()),
        "test_samples": int(test.sum()),
        "train_markets": int(n_markets_train),
        "test_markets": int(len(set(mk[test]))),
        "mae_persistence_dollars": round(mae(base[test]), 5),
        "mae_momentum_dollars": round(float(np.mean(np.abs(mom_pred - xb[test]))), 5),
        "mae_ridge_dollars": round(mae(pred_r), 5),
        "mae_hgb_dollars": round(mae(pred_h), 5),
        "hgb_minus_persistence_mae_ci95": [round(diff_ci[0], 5), round(diff_ci[1], 5)] if diff_ci[0] is not None else None,
        "improvement_vs_persistence_pct": round(100 * (mae(base[test]) - mae(pred_h)) / mae(base[test]), 2),
        "target_hit_base_rate_test": round(float(hit[test].mean()), 4),
        "target_hit_brier_hgb": round(brier, 5),
        "target_hit_brier_base_rate": round(brier_base, 5),
        "target_hit_mean_pred_vs_observed": [round(float(p_hit.mean()), 4), round(float(hit[test].mean()), 4)],
        "target_hit_logistic_brier": round(float(np.mean((p_hit_log - hit[test]) ** 2)), 5),
        "policy_threshold_chosen_on_train": th,
        "policy": out_policy,
    }


def main():
    src = Path(sys.argv[1])
    out = Path(sys.argv[2])
    markets = load(src)
    n_train = int(math.floor(len(markets) * TRAIN_FRAC))
    results = {
        "schema": "road90-dev-bid.v1",
        "source": str(src.name),
        "source_markets": len(markets),
        "split": {"train_markets": n_train, "test_markets": len(markets) - n_train, "rule": "first 70% by open time"},
        "delay_s": DELAY, "target_dollars": TARGET, "fee_rule": "ceil(0.07*p*(1-p)) per contract, entry and exit",
        "horizons": {},
    }
    for h in HORIZONS:
        results["horizons"][str(h)] = run_horizon(markets, h, n_train)
        print(h, json.dumps({k: results["horizons"][str(h)].get(k) for k in
                             ["train_samples", "test_samples", "mae_persistence_dollars", "mae_hgb_dollars",
                              "improvement_vs_persistence_pct", "target_hit_brier_hgb", "target_hit_brier_base_rate"]}))
    out.write_text(json.dumps(results, indent=1), encoding="utf-8")
    print("wrote", out)


if __name__ == "__main__":
    main()
