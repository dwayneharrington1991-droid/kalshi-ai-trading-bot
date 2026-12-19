"""Fresh untouched test of the frozen 5 s and 10 s candidate (command 90228). Pre-registered in
docs/ROAD90_FRESH_VENUE_TEST_PREREG.md. Fit on 8-12 Oct only; scored once on 15-16 Oct.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression

import research_road90_venue_pred as VP
import research_road90_venue_pred_run as R

HORIZ = [5, 10]
FRESH = ["2026-10-15", "2026-10-16"]
OUT = Path.home() / ".kalshi-research" / "venue_fresh"


def run() -> dict:
    t0 = time.time()
    dev = [R.bars_for(d) for d in R.DEV]
    fresh = [R.bars_for(d) for d in FRESH]
    res = {"dev_days": R.DEV, "fresh_days": FRESH, "horizons": {}}
    m = len(HORIZ)
    for H in HORIZ:
        Xd = np.vstack([VP.dataset(b, H)[0] for b in dev]); yd = np.concatenate([VP.dataset(b, H)[1] for b in dev])
        mu, sd = Xd.mean(0), Xd.std(0); sd[sd == 0] = 1.0
        clf = LogisticRegression(max_iter=1000).fit((Xd - mu) / sd, yd)
        Xv, yv, Tv, bp, cp = [], [], [], [], []
        offset = 0
        for b in fresh:
            X, y, T = VP.dataset(b, H)
            if len(X) == 0:
                continue
            Xv.append(X); yv.append(y); Tv.append(T + offset)
            bp.append(VP.momentum_sign(b, T)); cp.append(clf.predict((X - mu) / sd))
            offset += len(b["price"]) + 1000
        yv = np.concatenate(yv); Tv = np.concatenate(Tv); bp = np.concatenate(bp); cp = np.concatenate(cp)
        base_ok = bp == yv; cand_ok = cp == yv
        diff, lo, hi = VP.block_bootstrap_diff(cand_ok, base_ok, Tv)
        boot = R._boot(cand_ok, base_ok, Tv)
        lo_b, hi_b = np.percentile(boot, [100 * 0.05 / m / 2, 100 * (1 - 0.05 / m / 2)])
        res["horizons"][str(H)] = {"n_fresh": int(len(yv)), "candidate_acc": round(float(cand_ok.mean()), 4),
                                   "baseline_acc": round(float(base_ok.mean()), 4), "diff": round(diff, 4),
                                   "ci95": [round(lo, 4), round(hi, 4)],
                                   "ci_bonferroni": [round(float(lo_b), 4), round(float(hi_b), 4)],
                                   "verdict": "adds_value_on_fresh_days" if lo_b > 0 else "no_demonstrated_value_on_fresh_days"}
    res["runtime_s"] = round(time.time() - t0, 1)
    return res


if __name__ == "__main__":
    r = run()
    OUT.mkdir(parents=True, exist_ok=True)
    p = OUT / f"venue_fresh_{int(time.time())}.json"
    p.write_text(json.dumps(r, indent=1), encoding="utf-8")
    print(json.dumps({"written": str(p), "horizons": r["horizons"]}, indent=1))
