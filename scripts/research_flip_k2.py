"""FLIP-K2 (Engine K development): can information ADDED to Kalshi's own trailing-side price predict official
late-market settlement flips better than that price alone? Research only.

Rows: FLIP1 prospective checkpoint rows (FLIP-G p_flip, leader, official_flip) for markets with the last-2-minute
Kalshi quote capture and collector order-book rows. Features at checkpoint T = close - tau (all observed <= T):
logit(Kalshi trailing mid), logit(FLIP-G p_flip), tau/120, Coinbase and Kraken one-sided executed share over the
last 30 s toward the trailing side. Logistic regression (L2) on the first 60% of markets by close time; Brier/log
loss on the last 40% versus Kalshi mid alone and FLIP-G alone (paired, market bootstrap). FLIP1's own decision is
untouched (it compares FLIP-G with a constant rate).
"""
import argparse
import json
import math
import random
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from research_flip_kalshi_compare import quote_at, trailing_book  # noqa: E402

EPS = 1e-3


def logit(p):
    p = min(1 - EPS, max(EPS, p))
    return math.log(p / (1 - p))


def flow_toward(ob, venue, T, trailing):
    r = ob.execute("SELECT SUM(buy_1s), SUM(sell_1s), COUNT(*) FROM book_seconds WHERE ts > ? AND ts <= ? AND venue=? "
                   "AND status='LIVE'", (T - 30, T, venue)).fetchone()
    if not r or not r[2] or r[2] < 15 or (r[0] or 0) + (r[1] or 0) <= 0:
        return None
    imb = (r[0] - r[1]) / (r[0] + r[1])
    return imb if trailing == "UP" else -imb


def fit(X, y, l2=1.0, iters=800, lr=0.3):
    n, k = len(X), len(X[0])
    mu = [sum(r[j] for r in X) / n for j in range(k)]
    sd = [max(1e-9, (sum((r[j] - mu[j]) ** 2 for r in X) / n) ** 0.5) for j in range(k)]
    Z = [[(r[j] - mu[j]) / sd[j] for j in range(k)] for r in X]
    w, b = [0.0] * k, 0.0
    for _ in range(iters):
        g, gb = [0.0] * k, 0.0
        for z, t in zip(Z, y):
            p = 1 / (1 + math.exp(-max(-35, min(35, b + sum(a * c for a, c in zip(w, z))))))
            for j in range(k):
                g[j] += (p - t) * z[j]
            gb += p - t
        w = [w[j] - lr * (g[j] / n + l2 * w[j] / n) for j in range(k)]
        b -= lr * gb / n
    return lambda r: 1 / (1 + math.exp(-max(-35, min(35, b + sum(a * (r[j] - mu[j]) / sd[j] for j, a in enumerate(w))))))


def boot(diffs_by_market, B=2000, seed=9):
    keys = list(diffs_by_market)
    rnd = random.Random(seed)
    vals = []
    for _ in range(B):
        s = n = 0.0
        for _k in keys:
            d = diffs_by_market[keys[rnd.randrange(len(keys))]]
            s += sum(d)
            n += len(d)
        vals.append(s / n if n else 0.0)
    vals.sort()
    return [round(vals[int(.025 * B)], 5), round(vals[int(.975 * B) - 1], 5)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", required=True)
    ap.add_argument("--quotes", required=True)
    ap.add_argument("--orderbook", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    qdb = sqlite3.connect(f"file:{a.quotes}?mode=ro", uri=True)
    ob = sqlite3.connect(f"file:{a.orderbook}?mode=ro", uri=True, timeout=10)
    closes = dict(qdb.execute("SELECT ticker, MAX(closes_ts) FROM last2_quotes GROUP BY ticker").fetchall())
    data = []
    for line in open(a.rows):
        r = json.loads(line)
        if not isinstance(r, dict) or "ticker" not in r or r["ticker"] not in closes:
            continue
        close, tau = closes[r["ticker"]], r["tau"]
        q = quote_at(qdb, r["ticker"], close, tau)
        if q is None:
            continue
        bid, ask, _ = trailing_book(q, r["leader"])
        if bid is None or ask is None or not 0 <= bid <= ask <= 1:
            continue
        trailing = "DOWN" if r["leader"] == "UP" else "UP"
        T = close - tau
        cb, kr = flow_toward(ob, "coinbase", T, trailing), flow_toward(ob, "kraken", T, trailing)
        data.append({"ticker": r["ticker"], "close": close, "tau": tau, "y": r["official_flip"],
                     "kalshi": (bid + ask) / 2, "flipg": r["p_flip"],
                     "x": [logit((bid + ask) / 2), logit(r["p_flip"]), tau / 120,
                           0.0 if cb is None else cb, 0.0 if kr is None else kr,
                           1.0 if cb is None else 0.0, 1.0 if kr is None else 0.0]})
    order = sorted({d["close"] for d in data})
    cut = order[int(len(order) * 0.6)] if order else 0
    tr = [d for d in data if d["close"] < cut]
    va = [d for d in data if d["close"] >= cut]
    rep = {"study": "FLIP-K2 development (research)", "rows": len(data), "train_rows": len(tr), "val_rows": len(va),
           "train_markets": len({d["ticker"] for d in tr}), "val_markets": len({d["ticker"] for d in va}),
           "train_flips": sum(d["y"] for d in tr), "val_flips": sum(d["y"] for d in va)}
    if tr and va and 0 < sum(d["y"] for d in tr) < len(tr):
        model = fit([d["x"] for d in tr], [d["y"] for d in tr])
        res, diffs_k = {}, {}
        for name, prob in (("kalshi_mid", lambda d: d["kalshi"]), ("flipg", lambda d: d["flipg"]),
                           ("flip_k2", lambda d: model(d["x"]))):
            br = [(prob(d) - d["y"]) ** 2 for d in va]
            res[name] = round(sum(br) / len(br), 5)
            if name == "flip_k2":
                for d, b2 in zip(va, br):
                    diffs_k.setdefault(d["ticker"], []).append(b2 - (d["kalshi"] - d["y"]) ** 2)
        rep["val_brier"] = res
        rep["k2_minus_kalshi_ci95_markets"] = boot(diffs_k)
        by_tau = {}
        for d in va:
            x = by_tau.setdefault(str(d["tau"]), [0, 0.0, 0.0])
            x[0] += 1
            x[1] += (model(d["x"]) - d["y"]) ** 2
            x[2] += (d["kalshi"] - d["y"]) ** 2
        rep["val_by_tau"] = {k: {"n": v[0], "brier_k2": round(v[1] / v[0], 5), "brier_kalshi": round(v[2] / v[0], 5)}
                             for k, v in sorted(by_tau.items())}
    Path(a.out).write_text(json.dumps(rep, indent=1))
    print(json.dumps(rep, indent=1))


if __name__ == "__main__":
    main()
