"""Fit and freeze IND1: an independent BTC-only opening model (no Kalshi inputs). Fit window excludes every
protected evaluation (V3/V4/V5 windows end by 2026-11-27 12:40; OF1 evaluation starts 2026-11-29 03:15)."""
import json, sqlite3, hashlib
import numpy as np

FEATURES = ["micro_1m_return_fraction", "return_3m", "return_5m", "bollinger_z", "vwap_deviation",
            "advanced_1m_wilder_rsi14", "advanced_15m_wilder_rsi14"]
FIT_FROM, FIT_TO = "2026-11-27T12:45:00+00:00", "2026-11-29T03:00:00+00:00"
L2 = 10.0
a = sqlite3.connect("file:/home/opc/dual-ai-alerts/sent.sqlite3?mode=ro", uri=True)
out = {t: o for t, o in a.execute("select ticker,outcome from outcomes7") if o in ("UP", "DOWN")}
rows = a.execute("select ticker, opens_at from openings where kind='READY' and opens_at>=? and opens_at<? order by opens_at",
                 (FIT_FROM, FIT_TO)).fetchall()
j = sqlite3.connect("file:/home/opc/kalshi-preview-upgrade/logs/upgraded-live-8768.db?mode=ro", uri=True, timeout=5)
X, Y = [], []
for t, _ in rows:
    if t not in out:
        continue
    r = j.execute("select payload from btc_engine_opening where mode=? and ticker=?", ("PUBLIC MARKET DATA", t)).fetchone()
    if not r:
        continue
    v = (json.loads(r[0]).get("frozen_features") or {}).get("values") or {}
    x = [v.get(f) for f in FEATURES]
    if any(not isinstance(z, (int, float)) for z in x):
        continue
    X.append(x); Y.append(1.0 if out[t] == "UP" else 0.0)
X, Y = np.array(X), np.array(Y)
mu, sd = X.mean(0), X.std(0) + 1e-12
Z = np.c_[np.ones(len(X)), np.clip((X - mu) / sd, -5, 5)]
w = np.zeros(Z.shape[1])
for _ in range(100):
    p = 1 / (1 + np.exp(-Z @ w)); g = Z.T @ (p - Y) + L2 * np.r_[0, w[1:]]
    H = (Z * (p * (1 - p))[:, None]).T @ Z + L2 * np.diag(np.r_[0, np.ones(len(w) - 1)])
    w -= np.linalg.solve(H, g)
p = 1 / (1 + np.exp(-Z @ w))
art = {"model_id": None, "name": "IND1 independent BTC-only opening model (research only)", "features": FEATURES,
       "mean": mu.tolist(), "scale": sd.tolist(), "clip": 5.0, "intercept": float(w[0]), "weights": w[1:].tolist(),
       "l2": L2, "fit_window": [FIT_FROM, FIT_TO], "fit_markets": int(len(Y)), "fit_up_rate": float(Y.mean()),
       "fit_in_sample_brier": float(np.mean((p - Y) ** 2)), "inputs": "frozen AI #1 opening features only; no Kalshi price"}
blob = json.dumps({k: art[k] for k in art if k != "model_id"}, sort_keys=True).encode()
art["model_id"] = hashlib.sha256(blob).hexdigest()[:16]
print(json.dumps(art, indent=1))
