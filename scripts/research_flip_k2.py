"""FLIP-K2 (Engine K development): can information ADDED to Kalshi's own trailing-side price predict official
late-market settlement flips better than that price alone? Research only.

Rows: development-only FLIP1-style checkpoint rows (FLIP-G p_flip, leader, official_flip) for markets with the
last-2-minute Kalshi quote capture and collector order-book rows. Never select or tune this model on protected
FLIP1 prospective outcomes. Features at checkpoint T = close - tau (all observed <= T):
logit(Kalshi trailing mid), logit(FLIP-G p_flip), tau/120, Coinbase and Kraken one-sided executed share over the
last 30 s toward the trailing side. Logistic regression (L2) on the first 60% of markets by close time, Platt
calibration on the next 20%, and untouched validation on the final 20%. Report raw and calibrated Brier against
Kalshi mid and FLIP-G, plus calibration reliability and paired market-bootstrap comparisons. FLIP1's own decision
is untouched (it compares FLIP-G with a constant rate).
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
import research_master as master  # noqa: E402

EPS = 1e-3
MIN_CALIBRATION_ROWS = 20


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


def reliability(probabilities, outcomes, bins=10):
    rows = []
    for i in range(bins):
        low, high = i / bins, (i + 1) / bins
        indices = [j for j, p in enumerate(probabilities)
                   if low <= p < high or (i == bins - 1 and p == 1)]
        if indices:
            rows.append({"lower": round(low, 2), "upper": round(high, 2), "n": len(indices),
                         "mean_probability": round(sum(probabilities[j] for j in indices) / len(indices), 5),
                         "observed_rate": round(sum(outcomes[j] for j in indices) / len(indices), 5)})
    return rows


def validate_model_row(row):
    if row.get("leader") not in ("UP", "DOWN"):
        raise ValueError("FLIP-K2 row has an invalid leader")
    if type(row.get("official_flip")) is not int or row["official_flip"] not in (0, 1):
        raise ValueError("FLIP-K2 row has an invalid settlement label")
    probability = row.get("p_flip")
    if (isinstance(probability, bool) or not isinstance(probability, (int, float))
            or not math.isfinite(probability) or not 0 <= probability <= 1):
        raise ValueError("FLIP-K2 row has an invalid FLIP-G probability")
    tau = row.get("tau")
    if type(tau) is not int or tau not in (120, 90, 60, 30, 15):
        raise ValueError("FLIP-K2 row has an invalid checkpoint")


def evaluate(data):
    closes = sorted({row["close"] for row in data})
    train_cut = closes[int(len(closes) * .6)] if closes else 0
    calibration_cut = closes[int(len(closes) * .8)] if closes else 0
    train = [row for row in data if row["close"] < train_cut]
    calibration = [row for row in data if train_cut <= row["close"] < calibration_cut]
    validation = [row for row in data if row["close"] >= calibration_cut]
    train_y = [row["y"] for row in train]
    calibration_y = [row["y"] for row in calibration]
    rep = {
        "study": "FLIP-K2 development (research)",
        "rows": len(data), "train_rows": len(train), "calibration_rows": len(calibration),
        "val_rows": len(validation),
        "train_markets": len({row["ticker"] for row in train}),
        "calibration_markets": len({row["ticker"] for row in calibration}),
        "val_markets": len({row["ticker"] for row in validation}),
        "train_flips": sum(train_y), "calibration_flips": sum(calibration_y),
        "val_flips": sum(row["y"] for row in validation),
    }
    if not train or not calibration or not validation or not 0 < sum(train_y) < len(train_y):
        rep["status"] = "INSUFFICIENT_CHRONOLOGICAL_DATA"
        return rep

    model = fit([row["x"] for row in train], train_y)
    calibration_raw = [model(row["x"]) for row in calibration]
    calibrated = len(calibration) >= MIN_CALIBRATION_ROWS and len(set(calibration_y)) == 2
    calibrator = master.fit_platt(calibration_raw, calibration_y) if calibrated else None
    raw = [model(row["x"]) for row in validation]
    adjusted = [calibrator(probability) for probability in raw] if calibrator else None
    y = [row["y"] for row in validation]
    metrics = {
        "kalshi_mid": sum((row["kalshi"] - row["y"]) ** 2 for row in validation) / len(validation),
        "flipg": sum((row["flipg"] - row["y"]) ** 2 for row in validation) / len(validation),
        "flip_k2_raw": sum((probability - target) ** 2 for probability, target in zip(raw, y)) / len(y),
        "flip_k2_calibrated": (sum((probability - target) ** 2 for probability, target in zip(adjusted, y))
                               / len(y) if adjusted is not None else None),
    }
    diffs_raw, diffs_adjusted = {}, {}
    for row, raw_probability in zip(validation, raw):
        difference = (raw_probability - row["y"]) ** 2 - (row["kalshi"] - row["y"]) ** 2
        group = diffs_raw.setdefault(row["ticker"], [])
        group.append(difference)
    if adjusted is not None:
        for row, probability in zip(validation, adjusted):
            difference = (probability - row["y"]) ** 2 - (row["kalshi"] - row["y"]) ** 2
            diffs_adjusted.setdefault(row["ticker"], []).append(difference)

    rep.update({
        "status": "RESEARCH_ONLY",
        "calibration_status": "CALIBRATED" if calibrated else "UNCALIBRATED",
        "val_brier": {name: round(value, 5) if value is not None else None
                      for name, value in metrics.items()},
        "raw_minus_kalshi_ci95_markets": boot(diffs_raw),
        "calibrated_minus_kalshi_ci95_markets": boot(diffs_adjusted) if calibrated else None,
        "raw_reliability": reliability(raw, y),
        "calibrated_reliability": reliability(adjusted, y) if adjusted is not None else None,
    })
    by_tau = {}
    for row, raw_probability in zip(validation, raw):
        values = by_tau.setdefault(str(row["tau"]), {"n": 0, "raw": 0.0, "calibrated": 0.0,
                                                     "kalshi": 0.0})
        values["n"] += 1
        values["raw"] += (raw_probability - row["y"]) ** 2
        values["kalshi"] += (row["kalshi"] - row["y"]) ** 2
    if adjusted is not None:
        for row, probability in zip(validation, adjusted):
            by_tau[str(row["tau"])]["calibrated"] += (probability - row["y"]) ** 2
    rep["val_by_tau"] = {
        tau: {"n": values["n"], "brier_k2_raw": round(values["raw"] / values["n"], 5),
              "brier_k2_calibrated": (round(values["calibrated"] / values["n"], 5) if adjusted is not None else None),
              "brier_kalshi": round(values["kalshi"] / values["n"], 5)}
        for tau, values in sorted(by_tau.items())
    }
    return rep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", required=True, help="development-only FLIP1-style rows; exclude protected prospective outcomes")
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
        validate_model_row(r)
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
    rep = evaluate(data)
    Path(a.out).write_text(json.dumps(rep, indent=1))
    print(json.dumps(rep, indent=1))


if __name__ == "__main__":
    main()
