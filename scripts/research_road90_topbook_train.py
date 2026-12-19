"""Top-of-book variant (DEVELOPMENT ONLY): train the seven architectures on a 1-level tensor from the dev bundle.

The dev bundle has top-of-book quotes only (ub, ua, ubs, uas). Each window is 100 one-second states with the
single top level padded to the architectures' 10 levels with zeros. YES-side candidates only. Chronological
70/30 split by market. Labels are the converter's touch labels (resolved only). Result is exploratory and is
not evidence for the 10-level architectures.
"""
from __future__ import annotations

import bisect
import gzip
import json
import math
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_baseline as B  # noqa: E402
import research_road90_tensor as tz  # noqa: E402
import research_engine_c as E  # noqa: E402

W = 100
HORIZON, TARGET = 180, 25
EPOCHS, LR, BATCH = 6, 1e-3, 64
SEED = 0


def series_by_market(path: Path):
    out = {}
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            m = json.loads(line)
            ix = {c: i for i, c in enumerate(m["cols"])}
            opened = datetime.fromisoformat(m["opens_at"]).timestamp()
            states = []
            for r in m["rows"]:
                bid, ask = float(r[ix["ub"]]), float(r[ix["ua"]])
                if 0 < bid < 1 and 0 < ask < 1 and ask >= bid:
                    lv = np.zeros((tz.N_LEVELS, 4))
                    lv[0] = [bid, float(r[ix["ubs"]]), ask, float(r[ix["uas"]])]
                    states.append((opened + float(r[ix["t"]]), lv))
            out[m["ticker"]] = states
    return out


def build(rows, series):
    X, y, keep = [], [], []
    for r in rows:
        if r.get("side") != "yes" or r.get(f"hit_{HORIZON}s_{TARGET}c") not in (0, 1):
            continue
        st = series.get(r["ticker"])
        if not st:
            continue
        x, _ = tz.window_at(st, r["t"], W=W)
        if x is None:
            continue
        X.append(x); y.append(int(r[f"hit_{HORIZON}s_{TARGET}c"])); keep.append(r)
    return np.stack(X), np.asarray(y, dtype=np.float32), keep


def auc(scores, y):
    from sklearn.metrics import roc_auc_score
    return float(roc_auc_score(y, scores)) if len(set(y)) > 1 else None


def main():
    import torch
    torch.manual_seed(SEED); np.random.seed(SEED)
    rows = B.bundle_candidates(B.BUNDLE, Counter())
    series = series_by_market(B.BUNDLE)
    X, y, keep = build(rows, series)
    markets = sorted({r["ticker"] for r in keep}, key=lambda t: next(r["open_time"] for r in keep if r["ticker"] == t))
    cut = int(len(markets) * 0.7)
    train_m = set(markets[:cut])
    tr = np.array([r["ticker"] in train_m for r in keep])
    Xtr, ytr, Xte, yte = X[tr], y[tr], X[~tr], y[~tr]
    keep_te = [r for r, t in zip(keep, tr) if not t]
    mu = Xtr.reshape(-1, Xtr.shape[-1]).mean(0); sd = Xtr.reshape(-1, Xtr.shape[-1]).std(0) + 1e-6
    Xtr = (Xtr - mu) / sd; Xte = (Xte - mu) / sd
    result = {"status": "development_only_top_of_book_variant", "horizon_s": HORIZON, "target_c": TARGET,
              "markets_train": len(train_m), "markets_test": len(markets) - cut,
              "n_train": int(len(ytr)), "n_test": int(len(yte)), "base_rate_test": round(float(yte.mean()), 3),
              "baselines": {
                  "entry_ask_price_only": round(auc(np.array([-r["entry_ask"] for r in keep_te]), yte) or 0, 3),
                  "momentum_60s": round(auc(np.array([(r.get("mom_60s") or 0.0) for r in keep_te]), yte) or 0, 3)},
              "architectures": {}}
    models = E.build_models(W)
    for name, ctor in models.items():
        torch.manual_seed(SEED)
        net = ctor()
        opt = torch.optim.Adam(net.parameters(), lr=LR)
        loss_fn = torch.nn.BCEWithLogitsLoss()
        Xt = torch.tensor(Xtr, dtype=torch.float32); yt = torch.tensor(ytr)
        for _ in range(EPOCHS):
            perm = torch.randperm(len(Xt))
            net.train()
            for i in range(0, len(Xt), BATCH):
                idx = perm[i:i + BATCH]
                opt.zero_grad()
                loss = loss_fn(net(Xt[idx]), yt[idx])
                loss.backward(); opt.step()
        net.eval()
        with torch.no_grad():
            s = net(torch.tensor(Xte, dtype=torch.float32)).numpy()
        result["architectures"][name] = {"test_auc": round(auc(s, yte) or 0, 3), "final_train_loss": round(float(loss.item()), 4)}
        print(name, result["architectures"][name], flush=True)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
