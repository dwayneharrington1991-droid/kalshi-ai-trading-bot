"""Development-only baseline on the historical dev bundle (already examined; NOT independent evidence).

Adapts the bundle's per-second rows into the converter's series format, builds causal candidates with
reason-coded accounting, then fits price-only and price+momentum logistic baselines on the EARLIER
markets and scores the LATER markets (chronological split, markets never shared across splits).

Outputs are development diagnostics. Nothing here is a promotion, a shadow prediction or a live claim.
"""
from __future__ import annotations

import gzip
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_road90_dataset as ds  # noqa: E402

BUNDLE = Path(__file__).resolve().parents[2] / "handoff" / "dev_bundle_20261205" / "kalshi.jsonl.gz"


def _epoch(iso):
    return datetime.fromisoformat(iso).timestamp()


def bundle_candidates(path: Path, audit: Counter) -> list:
    """Each bundle market becomes a series of (time, yes_bid, yes_ask, bid_size, ask_size)."""
    rows = []
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            m = json.loads(line)
            cols = m["cols"]
            ix = {c: i for i, c in enumerate(cols)}
            opened, closed = _epoch(m["opens_at"]), _epoch(m["closes_at"])
            series = []
            for r in m["rows"]:
                t = float(r[ix["t"]])
                bid, ask = float(r[ix["ub"]]), float(r[ix["ua"]])
                if not (0 < bid < 1 and 0 < ask < 1 and ask >= bid):
                    continue
                series.append((opened + t, bid, ask, float(r[ix["ubs"]]), float(r[ix["uas"]])))
            if not series:
                audit["bundle:market_without_valid_quotes"] += 1
                continue
            meta = {"open_time": opened, "close_time": closed}
            rows.extend(ds._market_rows(m["ticker"], series, series[0][0], meta, audit))
    return rows


def _features(row: dict) -> list:
    return [row["entry_ask"], row["spread"], row["elapsed_from_open_s"] or 0.0,
            row["mom_60s"] if row["mom_60s"] is not None else 0.0,
            row["mom_120s"] if row["mom_120s"] is not None else 0.0,
            row["entry_size"] / (row["entry_size"] + row["exit_size"] + 1e-9)]


def run(horizon: int = 180, target: int = 25) -> dict:
    audit = Counter()
    rows = bundle_candidates(BUNDLE, audit)
    key = f"hit_{horizon}s_{target}c"
    labeled = [r for r in rows if key in r]
    labeled.sort(key=lambda r: r["open_time"] or 0)
    markets = sorted({r["ticker"] for r in labeled}, key=lambda t: next(r["open_time"] for r in labeled if r["ticker"] == t))
    cut = int(len(markets) * 0.7)
    train_m, test_m = set(markets[:cut]), set(markets[cut:])
    train = [r for r in labeled if r["ticker"] in train_m]
    test = [r for r in labeled if r["ticker"] in test_m]
    if len(train) < 30 or len(test) < 30:
        return {"status": "insufficient_labeled_candidates", "train": len(train), "test": len(test),
                "audit": dict(audit)}
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import roc_auc_score
    from sklearn.preprocessing import StandardScaler
    from sklearn.pipeline import make_pipeline

    def fit_eval(cols):
        X = np.array([[f(r) for f in cols] for r in train], dtype=float)
        y = np.array([r[key] for r in train])
        Xt = np.array([[f(r) for f in cols] for r in test], dtype=float)
        yt = np.array([r[key] for r in test])
        if len(set(y)) < 2 or len(set(yt)) < 2:
            return None
        model = make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000))
        model.fit(X, y)
        p = model.predict_proba(Xt)[:, 1]
        return {"auc": round(float(roc_auc_score(yt, p)), 3), "test_base_rate": round(float(yt.mean()), 3)}

    price_only = [lambda r: r["entry_ask"], lambda r: r["spread"]]
    with_momentum = price_only + [lambda r: r["mom_60s"] or 0.0, lambda r: r["mom_120s"] or 0.0,
                                  lambda r: r["entry_size"] / (r["entry_size"] + r["exit_size"] + 1e-9)]
    return {"status": "development_only", "horizon_s": horizon, "target_c": target,
            "markets_train": len(train_m), "markets_test": len(test_m),
            "candidates_train": len(train), "candidates_test": len(test),
            "price_only": fit_eval(price_only), "price_momentum_size": fit_eval(with_momentum),
            "audit": dict(audit)}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
