"""Fit and freeze CAL1 (Platt-recalibrated AI #1) and GBX1 (BTC-only gradient-boosted trees with collector order
flow) on markets outside every protected evaluation (2026-11-27 12:45 -> 2026-11-29 03:00 UTC). No Kalshi prices.
Writes cand2_models.pkl + cand2_meta.json to the given folder."""
import json, math, pickle, sqlite3, sys, hashlib
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression

FIT_FROM, FIT_TO = "2026-11-27T12:45:00+00:00", "2026-11-29T03:00:00+00:00"
BTC = ["micro_1m_return_fraction", "return_3m", "return_5m", "return_15m", "bollinger_z", "vwap_deviation",
       "advanced_1m_wilder_rsi14", "advanced_15m_wilder_rsi14", "volatility_24h", "distance_scaled",
       "micro_1m_realized_volatility_per_sqrt_second"]
FLOW = ["cb_imb_60", "cb_imb_300", "kr_imb_60", "kr_imb_300", "cb_cvd_300", "kr_cvd_300", "cb_book_025", "kr_book_025",
        "cb_wall_bal", "kr_wall_bal"]


def flow_at(db, opens_ts):
    """Order flow from collector rows at/before the opening; both venues LIVE, newest row <= 2 s old."""
    out = {}
    for v, pre in (("coinbase", "cb"), ("kraken", "kr")):
        rows = db.execute("SELECT ts,status,buy_1s,sell_1s,cvd,imb_025,top_bid_wall,top_ask_wall FROM book_seconds "
                          "WHERE venue=? AND ts>? AND ts<=? ORDER BY ts", (v, opens_ts - 300, opens_ts)).fetchall()
        if len(rows) < 290 or rows[-1][1] != "LIVE" or opens_ts - rows[-1][0] > 2:
            return None
        for w in (60, 300):
            b = sum(r[2] or 0 for r in rows if r[0] > opens_ts - w); s = sum(r[3] or 0 for r in rows if r[0] > opens_ts - w)
            out[f"{pre}_imb_{w}"] = (b - s) / (b + s) if b + s else 0.0
        out[f"{pre}_cvd_300"] = (rows[-1][4] or 0) - (rows[0][4] or 0)
        out[f"{pre}_book_025"] = rows[-1][5] or 0.0
        bw, aw = rows[-1][6] or 0.0, rows[-1][7] or 0.0
        out[f"{pre}_wall_bal"] = (bw - aw) / (bw + aw) if bw + aw else 0.0
    return out


if __name__ == "__main__":
    from datetime import datetime
    OUT = sys.argv[1]
    a = sqlite3.connect("file:/home/opc/dual-ai-alerts/sent.sqlite3?mode=ro", uri=True)
    j = sqlite3.connect("file:/home/opc/kalshi-preview-upgrade/logs/upgraded-live-8768.db?mode=ro", uri=True, timeout=5)
    f = sqlite3.connect("file:/home/opc/dual-ai-alerts/orderbook_research.sqlite3?mode=ro", uri=True, timeout=5)
    out = {t: o for t, o in a.execute("select ticker,outcome from outcomes7") if o in ("UP", "DOWN")}
    X, P1, Y = [], [], []
    for t, opens, live in a.execute("select ticker,opens_at,live_up from openings where kind='READY' and opens_at>=? "
                                    "and opens_at<? order by opens_at", (FIT_FROM, FIT_TO)):
        if t not in out or not isinstance(live, (int, float)):
            continue
        r = j.execute("select payload from btc_engine_opening where mode=? and ticker=?", ("PUBLIC MARKET DATA", t)).fetchone()
        if not r:
            continue
        v = (json.loads(r[0]).get("frozen_features") or {}).get("values") or {}
        fl = flow_at(f, datetime.fromisoformat(opens).timestamp())
        if fl is None or any(not isinstance(v.get(k), (int, float)) for k in BTC):
            continue
        X.append([v[k] for k in BTC] + [fl[k] for k in FLOW]); P1.append(live); Y.append(1 if out[t] == "UP" else 0)
    X, Y, P1 = np.array(X), np.array(Y), np.array(P1)
    L = np.log(np.clip(P1, 1e-6, 1 - 1e-6) / (1 - np.clip(P1, 1e-6, 1 - 1e-6))).reshape(-1, 1)
    cal = LogisticRegression(C=1.0).fit(L, Y)
    gbx = HistGradientBoostingClassifier(max_depth=2, max_iter=60, learning_rate=0.05, l2_regularization=5.0,
                                         min_samples_leaf=15, random_state=7).fit(X, Y)
    blob = pickle.dumps({"cal1": cal, "gbx1": gbx})
    meta = {"fit_window": [FIT_FROM, FIT_TO], "fit_markets": int(len(Y)), "fit_up_rate": float(Y.mean()),
            "cal1": {"a": float(cal.coef_[0][0]), "b": float(cal.intercept_[0])},
            "gbx1": {"features": BTC + FLOW, "params": gbx.get_params()},
            "models_sha256": hashlib.sha256(blob).hexdigest(),
            "in_sample_brier": {"ai1": float(np.mean((P1 - Y) ** 2)),
                                "cal1": float(np.mean((cal.predict_proba(L)[:, 1] - Y) ** 2)),
                                "gbx1": float(np.mean((gbx.predict_proba(X)[:, 1] - Y) ** 2))},
            "inputs": "BTC frozen opening features + collector order flow at/before the opening; no Kalshi prices"}
    open(f"{OUT}/cand2_models.pkl", "wb").write(blob)
    json.dump(meta, open(f"{OUT}/cand2_meta.json", "w"), indent=1, default=str)
    print(json.dumps({k: meta[k] for k in ("fit_markets", "fit_up_rate", "cal1", "in_sample_brier", "models_sha256")}, indent=1))
