"""Individual evaluation of each engine on the dev bundle (DEVELOPMENT ONLY, not independent).

Same chronological holdout as the top-of-book study (70/30 by market), same YES-side candidates, same label
(touch of entry+25c within 180 s, resolved only). Each engine that can run on the bundle's data gets AUC on the holdout.
Engines that cannot run faithfully are recorded with the reason. Baselines: momentum_60s and entry-ask price-only.

Label mismatch, stated: engines D and E were built for different targets (mid direction; 2–5 min contract forecast).
Their AUC against the touch label is a comparison on one common label, not their native evaluation.
"""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_baseline as B  # noqa: E402
import research_road90_topbook_train as T  # noqa: E402
import research_road90_engine_d as D  # noqa: E402
import research_road90_engine_e as E  # noqa: E402

CANNOT = {
    "A": "needs Coinbase per-second rows (orderbook_research.sqlite3); not in the dev bundle (Oracle only)",
    "B": "needs VPIN from executed Coinbase/Kraken volume; the bundle has no executed-volume columns for those venues",
    "F": "needs derivatives snapshots (funding, OI, basis); the bundle has none; local store covers 1.17 days",
    "G": "needs the scanner ledger's events table (scalp.sqlite3, Oracle); not in the bundle",
    "I": "needs the cross-venue capture; the bundle has no other-venue prices",
    "K": "needs FLIP1 checkpoint rows and last-two-minute quotes; not in the bundle",
    "H": "no engine H module identified",
    "J": "no engine J module and no registered study",
}


def auc(scores, y):
    from sklearn.metrics import roc_auc_score
    return float(roc_auc_score(y, scores)) if len(set(y)) > 1 else None


def se_auc(n_pos, n_neg):
    return float(np.sqrt(1 / (12 * n_pos) + 1 / (12 * n_neg))) if n_pos and n_neg else None


MAX_STATE_AGE_S = 10.0


def mid_at(states, times, tt):
    """Mid of the last state at or before tt, if that state is at most MAX_STATE_AGE_S old; else None."""
    import bisect
    i = bisect.bisect_right(times, tt) - 1
    if i < 0 or tt - times[i] > MAX_STATE_AGE_S:
        return None
    lv = states[i][1]
    return (lv[0, 0] + lv[0, 2]) / 2


def mid_grid(states, times, t, seconds):
    """One value per second for the `seconds` seconds ending at t (forward-filled up to MAX_STATE_AGE_S)."""
    vals = [mid_at(states, times, t - k) for k in range(seconds - 1, -1, -1)]
    return None if any(v is None for v in vals) else vals


def e_features(row, states, times):
    t = row["t"]
    cur = mid_at(states, times, t)
    def ret(sec):
        past = mid_at(states, times, t - sec)
        return None if past is None or cur is None else cur - past
    return {"ask": row["entry_ask"], "spread": row.get("spread"), "elapsed": row.get("elapsed_from_open_s"),
            "secs_left": row.get("remaining_to_close_s"), "ret15": ret(15), "ret30": ret(30), "ret60": ret(60),
            "ret120": ret(120), "ask_chg5": None}


def run():
    rows = B.bundle_candidates(B.BUNDLE, Counter())
    series = T.series_by_market(T.B.BUNDLE)
    X, y, keep = T.build(rows, series)
    markets = sorted({r["ticker"] for r in keep}, key=lambda t: next(r["open_time"] for r in keep if r["ticker"] == t))
    cut = int(len(markets) * 0.7)
    test_m = set(markets[cut:])
    te = [r for r in keep if r["ticker"] in test_m]
    yte = np.array([int(r[f"hit_{T.HORIZON}s_{T.TARGET}c"]) for r in te])
    n_pos, n_neg = int(yte.sum()), int(len(yte) - yte.sum())
    out = {"status": "development_only", "holdout_candidates": len(te), "positives": n_pos, "negatives": n_neg,
           "auc_standard_error_approx": round(se_auc(n_pos, n_neg) or 0, 3), "engines": {}, "baselines": {}, "cannot_run": CANNOT}
    out["baselines"]["momentum_60s"] = auc([(r.get("mom_60s") or 0.0) for r in te], yte)
    out["baselines"]["entry_ask_price_only"] = auc([-r["entry_ask"] for r in te], yte)
    # D: Chronos-Bolt tiny, probability of a mid rise over 180 s from a 300 s mid context
    pipe = D.load_pipeline()
    d_rows, d_scores = [], []
    for r, yy in zip(te, yte):
        st = series[r["ticker"]]
        tm = [x[0] for x in st]
        mids = mid_grid(st, tm, r["t"], D.CONTEXT_S)
        if mids is None:
            continue  # engine D abstains: no full 300 s of mid context. No placeholder score is used.
        d_rows.append(yy)
        d_scores.append(D.prob_up(pipe, mids))
    d_auc = auc(d_scores, np.array(d_rows)) if d_rows else None
    out["engines"]["D_chronos_bolt_tiny"] = {"auc": d_auc, "n_scored": len(d_rows), "n_holdout": len(te),
                                           "positives_scored": int(sum(d_rows)),
                                           "note": "scored only where a full 300 s mid context exists; others abstain"}
    # E: frozen SCALP2-P at horizon 120 s with the features derivable from the bundle (partial coverage)
    model = E.load_model()
    e_scores, e_y = [], []
    for r, yy in zip(te, yte):
        st = series[r["ticker"]]
        f = e_features(r, st, [x[0] for x in st])
        if not any(v is not None for v in f.values()):
            continue  # abstain: no feature available. No placeholder score is used.
        e_y.append(yy)
        e_scores.append(E.predict(model, "120", f))
    out["engines"]["E_scalp2p_partial_h120"] = {"auc": auc(e_scores, np.array(e_y)) if e_y else None,
                                              "n_scored": len(e_y), "n_holdout": len(te),
                                              "coverage": "partial: ask, spread, elapsed, secs_left, ret15/30/60/120; ask_chg5 and 20 micro/book features missing"}
    return out


if __name__ == "__main__":
    import json
    print(json.dumps(run(), indent=2))
