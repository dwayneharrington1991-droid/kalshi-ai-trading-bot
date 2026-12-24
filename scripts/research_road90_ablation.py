"""Ablation on the dev-bundle holdout (DEVELOPMENT ONLY). Each runnable engine is removed in turn; MASTER with and
without it is compared with the strongest single model. Two views are reported:
  gated   = research_road90_master_combiner.combine (its coverage and disagreement abstention rules apply)
  bare    = fixed-weight logit average with no gates, so every scored row is combined (measures contribution only)
Scores are per row (same rows for all variants). Brier and AUC on the matched rows. Underpowered by design; see report.
"""
from __future__ import annotations

import json
import math
import sys
from collections import Counter
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_baseline as B  # noqa: E402
import research_road90_topbook_train as T  # noqa: E402
import research_road90_engine_eval as EV  # noqa: E402
import research_road90_engine_d as D  # noqa: E402
import research_road90_engine_e as E  # noqa: E402

WEIGHTS = {"D": 1.0, "E": 1.0}


def _logit(p):
    p = min(1 - 1e-6, max(1e-6, p))
    return math.log(p / (1 - p))


def _sig(z):
    return 1 / (1 + math.exp(-z))


def per_row_scores():
    rows = B.bundle_candidates(B.BUNDLE, Counter())
    series = T.series_by_market(T.B.BUNDLE)
    X, y, keep = T.build(rows, series)
    markets = sorted({r["ticker"] for r in keep}, key=lambda t: next(r["open_time"] for r in keep if r["ticker"] == t))
    cut = int(len(markets) * 0.7)
    te = [r for r in keep if r["ticker"] in set(markets[cut:])]
    pipe = D.load_pipeline()
    model = E.load_model()
    out = []
    for r in te:
        st = series[r["ticker"]]
        tm = [x[0] for x in st]
        y_hit = int(r[f"hit_{T.HORIZON}s_{T.TARGET}c"])
        d = None
        mids = EV.mid_grid(st, tm, r["t"], D.CONTEXT_S)
        if mids is not None:
            d = D.prob_up(pipe, mids)
        f = EV.e_features(r, st, tm)
        e = E.predict(model, "120", f) if any(v is not None for v in f.values()) else None
        out.append({"y": y_hit, "D": d, "E": e, "mom": r.get("mom_60s"), "ask": r["entry_ask"]})
    return out


def combine_bare(row, engines):
    vals = [(WEIGHTS[k], _logit(row[k])) for k in engines if row[k] is not None]
    if not vals:
        return None
    return _sig(sum(w * z for w, z in vals) / sum(w for w, _ in vals))


def brier(p, y):
    return float(np.mean([(a - b) ** 2 for a, b in zip(p, y)]))


def run():
    from sklearn.metrics import roc_auc_score
    rows = per_row_scores()
    matched = [r for r in rows if r["D"] is not None and r["E"] is not None]
    yy = [r["y"] for r in matched]
    def score_list(fn):
        ps, ys = [], []
        for r in matched:
            p = fn(r)
            if p is not None:
                ps.append(p); ys.append(r["y"])
        return ps, ys
    variants = {
        "E_alone": lambda r: r["E"],
        "D_alone": lambda r: r["D"],
        "MASTER_both_bare": lambda r: combine_bare(r, ["D", "E"]),
        "MASTER_without_E_bare": lambda r: combine_bare(r, ["D"]),
        "MASTER_without_D_bare": lambda r: combine_bare(r, ["E"]),
    }
    report = {"status": "development_only", "matched_rows": len(matched), "positives": int(sum(yy)),
              "note": "two engines only: removing one leaves one input, so the gated combiner abstains for every row; "
                      "the 'without' variants therefore equal the single engine; underpowered (SE of AUC ~0.1)",
              "variants": {}}
    for name, fn in variants.items():
        ps, ys = score_list(fn)
        auc = float(roc_auc_score(ys, ps)) if len(set(ys)) > 1 and len(ps) else None
        report["variants"][name] = {"n": len(ps), "auc": auc, "brier": brier(ps, ys) if ps else None}
    base = sum(yy) / len(yy)
    report["constant_base_rate_brier"] = round(base * (1 - base), 6)
    report["gated_combiner_rule"] = "requires >= 2 fresh inputs; with 2 engines, removing one always abstains"
    return report


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
