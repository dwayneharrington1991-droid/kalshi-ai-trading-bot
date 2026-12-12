"""ROAD TO 90 development: price-only baseline, feature-group ablation, and five-minute robustness checks.

DEVELOPMENT ONLY. Same data, labels, and chronological 78/34 market split as research_road90_dev_bid.py.
Settlement-aware probability uses the Kalshi/BTC reference price in the quote stream (`ref`) and realized
volatility from `micro_1m_realized_volatility_per_sqrt_second`. `ref` is a spot PROXY, not official CF BRTI.
"""
import math
import sys
from pathlib import Path

import numpy as np
from scipy.stats import norm
from sklearn.ensemble import HistGradientBoostingRegressor

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_road90_dev_bid as dev  # noqa: E402

GROUPS = {
    "flag_side": [0],
    "price_bid_ask": [1, 2],
    "spread_mid": [3, 4],
    "depth": [5, 6],
    "momentum": [7, 8],
    "target_distance": [9],
    "time_remaining_quote_age": [10, 11],
    "micro_features": "micro",  # every column from index 12 on
}
FEATURE_SETS = {
    "price_only": ["flag_side", "price_bid_ask", "spread_mid"],
    "full": list(GROUPS),
}


def columns(group_names, n_cols):
    out = []
    for g in group_names:
        spec = GROUPS[g]
        if spec == "micro":
            out += list(range(12, n_cols))
        else:
            out += spec
    return sorted(set(out))


def settlement_fair_prob(X, tgt_dist_idx=9, rem_idx=10):
    """Fair P(UP) from a Gaussian random walk on the reference price (proxy, not CF BRTI).

    dist is (ref - strike)/strike. Sigma is per-sqrt-second vol times sqrt(remaining time). Vol column is
    micro_1m_realized_volatility... ; falls back to a constant if unavailable."""
    dist = X[:, tgt_dist_idx]
    rem = np.maximum(X[:, rem_idx], 1.0)
    vol_name = "micro_1m_realized_volatility_per_sqrt_second"
    vi = 12 + dev.MICRO_COLS.index(vol_name) if vol_name in dev.MICRO_COLS else None
    sig = X[:, vi] if vi is not None else np.full(len(X), 1e-4)
    sig = np.where(np.isfinite(sig) & (sig > 0), sig, np.nanmedian(sig[sig > 0]) if np.any(sig > 0) else 1e-4)
    z = dist / np.maximum(sig * np.sqrt(rem), 1e-9)
    return norm.cdf(z)


def policy_eval(net_sel, markets_sel):
    if net_sel.size == 0:
        return {"trades": 0}
    per = {}
    for n, m in zip(net_sel, markets_sel):
        per.setdefault(int(m), []).append(n)
    lo, hi = dev.boot_ci({k: np.array(v) for k, v in per.items()})
    return {
        "trades": int(net_sel.size),
        "markets": len(per),
        "mean_net": round(float(net_sel.mean()), 4),
        "ci95": [round(lo, 4), round(hi, 4)],
        "profitable": round(float((net_sel > 0).mean()), 4),
    }


def horizon_block(markets, h, n_train):
    X, Y, meta = dev.build(markets, h)
    mk = np.array([m[0] for m in meta])
    train = mk < n_train
    test = ~train
    ch, base, ea, xb = Y[:, 0], Y[:, 2], Y[:, 3], Y[:, 4]
    nets = np.array([dev.net_of(ea[i], xb[i]) for i in range(len(X))])
    tr = np.where(train)[0]
    te = np.where(test)[0]
    res = {"horizon_s": h, "test_opportunities": int(te.size), "n_cols": X.shape[1]}

    # Forecast error and policies per feature family
    for name, groups in FEATURE_SETS.items():
        cols = columns(groups, X.shape[1])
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
            mn = np.mean([nets[i] for i in sel])
            if best is None or mn > best[1]:
                best = (th, mn)
        th = best[0] if best else None
        net_te = np.array([dev.net_of(ea[i], x) for i, x in zip(te, xh_te)])
        sel_te = te[net_te > th] if th is not None else np.array([], dtype=int)
        res[name] = {
            "mae": round(float(np.mean(np.abs(xh_te - xb[te]))), 5),
            "mae_persistence": round(float(np.mean(np.abs(base[te] - xb[te]))), 5),
            "threshold_on_train": th,
            "policy": policy_eval(nets[sel_te], mk[sel_te]),
        }

    # Settlement-aware probability baseline (proxy reference price)
    X_te = X[te]
    p_fair = settlement_fair_prob(X_te)
    # Buy UP if fair prob exceeds ask by a margin; for DOWN rows flag=0 uses 1-p_fair
    side_up = X_te[:, 0] > 0.5
    p_side = np.where(side_up, p_fair, 1 - p_fair)
    edge_tr = None
    X_tr = X[tr]
    p_tr = settlement_fair_prob(X_tr)
    p_side_tr = np.where(X_tr[:, 0] > 0.5, p_tr, 1 - p_tr)
    ask_tr = ea[tr]
    ask_te = ea[te]
    best = None
    for th in [0.0, 0.01, 0.02, 0.03, 0.05, 0.08]:
        sel = tr[(p_side_tr - ask_tr - 0.02) > th]
        if sel.size < 30:
            continue
        mn = np.mean([nets[i] for i in sel])
        if best is None or mn > best[1]:
            best = (th, mn)
    th = best[0] if best else None
    sel_te = te[(p_side - ask_te - 0.02) > th] if th is not None else np.array([], dtype=int)
    res["settlement_fair_prob_baseline"] = {
        "threshold_on_train": th,
        "policy": policy_eval(nets[sel_te], mk[sel_te]),
        "brier_vs_side_outcome": round(float(np.mean((p_side - (xb[te] > 0.5)) ** 2)), 5),
        "note": "proxy spot reference, not CF BRTI",
    }

    # Random selection at identical coverage as the price-only model policy
    rng = np.random.default_rng(0)
    cov = res["price_only"]["policy"].get("trades", 0)
    draws = []
    if cov:
        for _ in range(500):
            pick = rng.choice(te, size=min(cov, te.size), replace=False)
            draws.append(nets[pick].mean())
        res["random_same_coverage_mean_net"] = {
            "trades": cov,
            "mean": round(float(np.mean(draws)), 4),
            "p05": round(float(np.percentile(draws, 5)), 4),
            "p95": round(float(np.percentile(draws, 95)), 4),
        }
    # Entry-band selection (predeclared priority bands 30-35 and 36-45 cents)
    for lo, hi, name in [(0.30, 0.35, "band_30_35"), (0.36, 0.45, "band_36_45")]:
        band = te[(ea[te] >= lo) & (ea[te] <= hi)]
        res[name] = policy_eval(nets[band], mk[band]) if band.size else {"trades": 0}
    res["unconditional_test"] = policy_eval(nets[te], mk[te])
    return res


def delay_sensitivity(markets, n_train, h=300):
    out = {}
    orig = dev.DELAY
    for d in [3.0, 5.0, 10.0, 15.0]:
        dev.DELAY = d
        X, Y, meta = dev.build(markets, h)
        mk = np.array([m[0] for m in meta])
        te = np.where(mk >= n_train)[0]
        if te.size == 0:
            continue
        nets = np.array([dev.net_of(Y[i, 3], Y[i, 4]) for i in te])
        out[f"delay_{int(d)}s_unconditional_mean_net"] = round(float(nets.mean()), 4)
        out[f"delay_{int(d)}s_n"] = int(te.size)
    dev.DELAY = orig
    return out


def main():
    src = Path(sys.argv[1])
    out = Path(sys.argv[2])
    import json
    markets = dev.load(src)
    n_train = int(math.floor(len(markets) * dev.TRAIN_FRAC))
    result = {"schema": "road90-ablation.v1", "source": src.name, "n_train_markets": n_train,
              "status": "DEVELOPMENT_ONLY_NOT_INDEPENDENT", "horizons": {}}
    for h in dev.HORIZONS:
        result["horizons"][str(h)] = horizon_block(markets, h, n_train)
        print(h, json.dumps({k: result["horizons"][str(h)][k] for k in
                             ["price_only", "full", "settlement_fair_prob_baseline"]}, default=str)[:600])
    result["delay_sensitivity_300s"] = delay_sensitivity(markets, n_train, 300)
    out.write_text(json.dumps(result, indent=1), encoding="utf-8")
    print("wrote", out)


if __name__ == "__main__":
    main()
