"""Runs the pre-registered venue-only predictive test (90225) on admitted days. Writes results locally."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_venue_pred as VP  # noqa: E402

DIR = Path.home() / ".kalshi-research" / "hist" / "binance"
OUT = Path.home() / ".kalshi-research" / "venue_pred"
DEV = ["2026-10-08", "2026-10-09", "2026-10-10", "2026-10-11", "2026-10-12"]
VAL = ["2026-10-13", "2026-10-14"]


def bars_for(day: str) -> dict:
    cache = OUT / f"bars_{day}.npz"
    if cache.exists():
        z = np.load(cache)
        return {"start": int(z["start"]), "buy": z["buy"], "sell": z["sell"], "count": z["count"], "price": z["price"]}
    b = VP.read_day(DIR / f"BTCUSDT-trades-{day}.zip")
    OUT.mkdir(parents=True, exist_ok=True)
    np.savez(cache, start=b["start"], buy=b["buy"], sell=b["sell"], count=b["count"], price=b["price"])
    return b


def stack(days):
    Xs, ys, Ts, Ms = [], [], [], []
    for d in days:
        bars = bars_for(d)
        out = {}
        for H in VP.HORIZONS:
            out[H] = VP.dataset(bars, H)
        Xs.append(out); Ms.append(VP.momentum_sign(bars, out[VP.HORIZONS[0]][2]))
    return Xs, Ms


def run() -> dict:
    t0 = time.time()
    dev = [bars_for(d) for d in DEV]
    val = [bars_for(d) for d in VAL]
    res = {"dev_days": DEV, "val_days": VAL, "horizons": {}}
    m = len(VP.HORIZONS)
    for H in VP.HORIZONS:
        Xd = np.vstack([VP.dataset(b, H)[0] for b in dev]); yd = np.concatenate([VP.dataset(b, H)[1] for b in dev])
        mu, sd = Xd.mean(0), Xd.std(0)
        sd[sd == 0] = 1.0
        clf = LogisticRegression(max_iter=1000).fit((Xd - mu) / sd, yd)
        Xv, yv, Tv = [], [], []
        base_pred, cand_pred = [], []
        offset = 0
        for b in val:
            X, y, T = VP.dataset(b, H)
            if len(X) == 0:
                continue
            Xv.append(X); yv.append(y); Tv.append(T + offset)
            base_pred.append(VP.momentum_sign(b, T)); cand_pred.append(clf.predict((X - mu) / sd))
            offset += len(b["price"]) + 1000   # keep decision times from different days in separate blocks
        Xv = np.vstack(Xv); yv = np.concatenate(yv); Tv = np.concatenate(Tv)
        bp = np.concatenate(base_pred); cp = np.concatenate(cand_pred)
        base_ok = (bp == yv); cand_ok = (cp == yv)
        diff, lo, hi = VP.block_bootstrap_diff(cand_ok, base_ok, Tv)
        alpha_lo = 0.05 / m
        from statistics import NormalDist
        # Bonferroni-adjusted bootstrap: rerun at the corrected level for the lower bound
        rng_lo, rng_hi = np.percentile(_boot(cand_ok, base_ok, Tv), [100 * alpha_lo / 2, 100 * (1 - alpha_lo / 2)])
        res["horizons"][str(H)] = {
            "n_dev": int(len(yd)), "n_val": int(len(yv)),
            "candidate_acc": round(float(cand_ok.mean()), 4), "baseline_acc": round(float(base_ok.mean()), 4),
            "diff": round(diff, 4), "ci95": [round(lo, 4), round(hi, 4)],
            "ci_bonferroni": [round(float(rng_lo), 4), round(float(rng_hi), 4)],
            "verdict": "candidate_adds_value" if rng_lo > 0 else "no_demonstrated_incremental_value"}
    res["runtime_s"] = round(time.time() - t0, 1)
    return res


def _boot(cand_ok, base_ok, T):
    rng = np.random.default_rng(VP.SEED)
    d = cand_ok.astype(float) - base_ok.astype(float)
    blocks = T // VP.BLOCK_S
    groups = [np.where(blocks == u)[0] for u in np.unique(blocks)]
    out = []
    for _ in range(VP.N_BOOT):
        pick = rng.integers(0, len(groups), len(groups))
        out.append(d[np.concatenate([groups[i] for i in pick])].mean())
    return out


if __name__ == "__main__":
    r = run()
    OUT.mkdir(parents=True, exist_ok=True)
    p = OUT / f"venue_pred_{int(time.time())}.json"
    p.write_text(json.dumps(r, indent=1), encoding="utf-8")
    print(json.dumps({"written": str(p), "horizons": r["horizons"]}, indent=1))
