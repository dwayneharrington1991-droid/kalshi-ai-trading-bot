"""XM0 - EXPLORATORY, RETROSPECTIVE check (not prospective, not a pass/fail test): do 1-minute cross-asset returns
from Coinbase public candles add anything to BTC-only returns for the KXBTC15M opening outcome?

Inputs: a JSON list of settled markets {t: ticker, o: opens_at, live: AI #1 P(UP), y: UP|DOWN} and Coinbase public
1-minute candles (fetched once, cached). Point in time: only candles that CLOSED at or before the open are used
(candle start <= open - 60 s). Chronological split: first 60% fit, last 40% evaluated once; L2 logistic, C fixed.
Usage: research_xm0_candles.py MARKETS.json CACHE_DIR OUT.json
"""
import json
import math
import random
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

PRODUCTS = ("BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD", "DOGE-USD", "BNB-USD", "PAXG-USD")
WINDOWS_MIN = (1, 5, 15)
C = 0.1


def fetch(product, start, end, cache):
    path = cache / f"{product}_{start}_{end}.json"
    if path.exists():
        return json.loads(path.read_text())
    rows, t = [], start
    while t < end:
        e = min(t + 300 * 60, end)
        url = (f"https://api.exchange.coinbase.com/products/{product}/candles?granularity=60"
               f"&start={datetime.fromtimestamp(t, timezone.utc).isoformat()}&end={datetime.fromtimestamp(e, timezone.utc).isoformat()}")
        req = urllib.request.Request(url, headers={"User-Agent": "research-client"})
        with urllib.request.urlopen(req, timeout=20) as r:
            rows += json.loads(r.read())
        t = e
        time.sleep(0.15)
    path.write_text(json.dumps(rows))
    return rows


def closes(rows):
    return {int(r[0]): float(r[4]) for r in rows}         # [time, low, high, open, close, volume]


FILL_MIN = 5   # a minute with no trades has no candle; its price is the last close, if that is <= 5 min older


def close_at(cl, start):
    for k in range(FILL_MIN + 1):
        v = cl.get(start - 60 * k)
        if v:
            return v
    return None


def ret(cl, open_ts, w):
    a, b = close_at(cl, open_ts - 60 * (w + 1)), close_at(cl, open_ts - 60)  # candles that closed <= open
    return math.log(b / a) if a and b else None


def fit_logit(X, y, c=C, iters=3000, lr=0.5):
    mu, sd = X.mean(0), X.std(0) + 1e-12
    Z = (X - mu) / sd
    w, b = np.zeros(Z.shape[1]), 0.0
    for _ in range(iters):
        p = 1 / (1 + np.exp(-(Z @ w + b)))
        w -= lr * (Z.T @ (p - y) / len(y) + w / (c * len(y)))
        b -= lr * float(np.mean(p - y))
    return lambda X2: 1 / (1 + np.exp(-(((X2 - mu) / sd) @ w + b)))


def brier(p, y):
    return float(np.mean((p - y) ** 2))


def paired_ci(a, b, y, reps=2000, seed=7):
    d = (b - y) ** 2 - (a - y) ** 2
    rng = random.Random(seed)
    m = sorted(float(np.mean([d[rng.randrange(len(d))] for _ in d])) for _ in range(reps))
    return [m[int(.025 * reps)], m[int(.975 * reps) - 1]]


def acc(p, y, th=0.55):
    calls = (p >= th) | (p <= 1 - th)
    right = int(np.sum(((p >= .5) == (y == 1)) & calls))
    return {"calls": int(calls.sum()), "right": right, "accuracy": right / calls.sum() if calls.sum() else None,
            "coverage": float(calls.mean())}


def main(markets_path, cache, out):
    cache = Path(cache); cache.mkdir(parents=True, exist_ok=True)
    mk = json.loads(Path(markets_path).read_text())
    ts = [int(datetime.fromisoformat(m["o"]).timestamp()) for m in mk]
    start, end = min(ts) - 3600, max(ts) + 60
    cl = {p: closes(fetch(p, start, end, cache)) for p in PRODUCTS}
    names_base = [f"btc_{w}m" for w in WINDOWS_MIN]
    alts = [p for p in PRODUCTS if p != "BTC-USD"]
    names_xm = names_base + [f"btc_minus_{p[:-4].lower()}_{w}m" for p in alts for w in WINDOWS_MIN]
    rows, missing = [], {p: 0 for p in PRODUCTS}
    for m, o in zip(mk, ts):
        r = {p: [ret(cl[p], o, w) for w in WINDOWS_MIN] for p in PRODUCTS}
        for p in PRODUCTS:
            missing[p] += any(v is None for v in r[p])
        if any(v is None for p in PRODUCTS for v in r[p]) or not isinstance(m.get("live"), (int, float)):
            continue
        base = r["BTC-USD"]
        xm = base + [base[i] - r[p][i] for p in alts for i in range(len(WINDOWS_MIN))]
        rows.append((base, xm, m["live"], 1.0 if m["y"] == "UP" else 0.0, m["o"]))
    n = len(rows); k = int(n * 0.6)
    B = np.array([r[0] for r in rows]); X = np.array([r[1] for r in rows])
    A1 = np.array([r[2] for r in rows]); Y = np.array([r[3] for r in rows])
    res = {"kind": "EXPLORATORY RETROSPECTIVE (not prospective; not a registered test)", "markets_complete": n,
           "missing_by_product": missing, "fit": [rows[0][4], rows[k - 1][4]], "eval": [rows[k][4], rows[-1][4]],
           "eval_n": n - k, "eval_up_rate": float(Y[k:].mean())}
    pb = fit_logit(B[:k], Y[:k])(B[k:]); px = fit_logit(X[:k], Y[:k])(X[k:])
    res["BASE_btc_only"] = {"brier": brier(pb, Y[k:]), **acc(pb, Y[k:])}
    res["XM_btc_plus_cross"] = {"brier": brier(px, Y[k:]), **acc(px, Y[k:])}
    res["AI1_recorded"] = {"brier": brier(A1[k:], Y[k:]), **acc(A1[k:], Y[k:])}
    res["base_rate_brier"] = brier(np.full(n - k, Y[:k].mean()), Y[k:])
    res["brier_xm_minus_base_ci95"] = paired_ci(pb, px, Y[k:])
    res["brier_xm_minus_ai1_ci95"] = paired_ci(A1[k:], px, Y[k:])
    for p in alts:                                         # leave-one-asset-in ablations
        idx = list(range(3)) + [3 + 3 * alts.index(p) + i for i in range(3)]
        pp = fit_logit(X[:k][:, idx], Y[:k])(X[k:][:, idx])
        res[f"BASE_plus_{p[:-4].lower()}"] = {"brier": brier(pp, Y[k:]), "minus_base_ci95": paired_ci(pb, pp, Y[k:])}
    Path(out).write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:4])
