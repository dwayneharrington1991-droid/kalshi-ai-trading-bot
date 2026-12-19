"""Evaluation of the top-of-book variant (DEVELOPMENT ONLY): AUC, calibration and net on the same holdout.

Reuses the training pipeline in research_road90_topbook_train.py. Adds:
  * calibration: Brier score and 5-bin expected calibration error (ECE) of model probabilities (sigmoid of logit),
    against the constant base-rate forecast and against the entry ask used as a probability.
  * net: a fixed-hold policy, buy at the entry ask and sell at the observed bid HORIZON seconds later, net of the
    repository fee formula on both legs (one contract, cents). Policies: take the trade when the model probability
    is >= 0.5; momentum rule (mom_60s >= +2c); price-only (entry ask <= 0.45); and all candidates. The fixed-hold
    exit is observed directly from the bundle path, not assumed, so this net is not the touch label.
"""
from __future__ import annotations

import bisect
import sys
from collections import Counter
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_topbook_train as T  # noqa: E402
import research_road90_ledger as L  # noqa: E402
import research_engine_c as E  # noqa: E402


def fixed_hold_exit(states, t_entry, horizon):
    times = [s[0] for s in states]
    end_idx = bisect.bisect_right(times, t_entry + horizon) - 1
    if end_idx < 0 or times[-1] < t_entry + horizon:
        return None
    return float(states[end_idx][1][0, 0])


def net_cents(entry, exit_bid):
    return round(exit_bid * 100) - round(entry * 100) - L.fee_cents(entry) - L.fee_cents(exit_bid)


def calibration(p, y, bins=5):
    p = np.clip(p, 0, 1)
    brier = float(np.mean((p - y) ** 2))
    edges = np.linspace(0, 1, bins + 1)
    ece = 0.0
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = (p >= lo) & ((p < hi) if hi < 1 else (p <= hi))
        if m.any():
            ece += m.mean() * abs(p[m].mean() - y[m].mean())
    return round(brier, 4), round(float(ece), 4)


def main():
    import torch
    from sklearn.metrics import roc_auc_score
    torch.manual_seed(T.SEED); np.random.seed(T.SEED)
    from collections import Counter as C
    rows = T.B.bundle_candidates(T.B.BUNDLE, C())
    series = T.series_by_market(T.B.BUNDLE)
    X, y, keep = T.build(rows, series)
    markets = sorted({r["ticker"] for r in keep}, key=lambda t: next(r["open_time"] for r in keep if r["ticker"] == t))
    cut = int(len(markets) * 0.7)
    train_m = set(markets[:cut])
    tr = np.array([r["ticker"] in train_m for r in keep])
    Xtr, ytr, Xte, yte = X[tr], y[tr], X[~tr], y[~tr]
    keep_te = [r for r, t in zip(keep, tr) if not t]
    mu = Xtr.reshape(-1, Xtr.shape[-1]).mean(0); sd = Xtr.reshape(-1, Xtr.shape[-1]).std(0) + 1e-6
    Xtr = (Xtr - mu) / sd; Xte = (Xte - mu) / sd
    exits = []
    for r in keep_te:
        ex = fixed_hold_exit(series[r["ticker"]], r["t"], T.HORIZON)
        exits.append(ex)
    have = np.array([e is not None for e in exits])
    entries = np.array([r["entry_ask"] for r in keep_te])
    mom = np.array([(r.get("mom_60s") or 0.0) for r in keep_te])
    base = float(yte.mean())
    out = {"status": "development_only", "n_test": int(len(yte)), "n_test_with_fixed_exit": int(have.sum()),
           "calibration_reference": {"base_rate_brier_ece": calibration(np.full(len(yte), base), yte),
                                     "entry_ask_as_probability_brier_ece": calibration(entries, yte)},
           "architectures": {}, "net_cents_mean": {}}
    nets_all = np.array([net_cents(e, x) if x is not None else 0 for e, x in zip(entries, exits)])
    policies = {"all_candidates": np.ones(len(yte), bool), "momentum_60s_rule": mom >= 0.02,
                "price_only_entry_le_0.45": entries <= 0.45}
    for name, m in policies.items():
        sel = m & have
        out["net_cents_mean"][name] = {"n": int(sel.sum()),
                                       "mean_net_cents": round(float(nets_all[sel].mean()), 2) if sel.any() else None}
    models = E.build_models(T.W)
    for name, ctor in models.items():
        torch.manual_seed(T.SEED)
        net = ctor()
        opt = torch.optim.Adam(net.parameters(), lr=T.LR)
        loss_fn = torch.nn.BCEWithLogitsLoss()
        Xt = torch.tensor(Xtr, dtype=torch.float32); yt = torch.tensor(ytr)
        for _ in range(T.EPOCHS):
            perm = torch.randperm(len(Xt)); net.train()
            for i in range(0, len(Xt), T.BATCH):
                idx = perm[i:i + T.BATCH]
                opt.zero_grad(); loss_fn(net(Xt[idx]), yt[idx]).backward(); opt.step()
        net.eval()
        with torch.no_grad():
            logit = net(torch.tensor(Xte, dtype=torch.float32)).numpy()
        prob = 1 / (1 + np.exp(-logit))
        auc = float(roc_auc_score(yte, logit))
        out["architectures"][name] = {"auc": round(auc, 3), "brier_ece": calibration(prob, yte)}
        sel_model = (prob >= 0.5) & have
        out["architectures"][name]["model_prob_ge_0.5_net"] = {
            "n": int(sel_model.sum()),
            "mean_net_cents": round(float(nets_all[sel_model].mean()), 2) if sel_model.any() else None}
        print(name, out["architectures"][name], flush=True)
    out["net_cents_mean"] = out["net_cents_mean"]
    import json
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
