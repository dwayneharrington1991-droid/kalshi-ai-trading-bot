"""ACCURACY FRONTIER (research only; BTC KXBTC15M; no alerts, no orders, no live change).

Question: at which point of a 15-minute market, and at what coverage, can a directional call reach 60/70/80/90%
accuracy on held-out markets, and does any model beat Kalshi's contemporaneous price?

Rules are frozen in research_artifacts/frontier1/spec.json BEFORE this script was run on data.

Models compared on IDENTICAL market-minutes:
  ENGINE  live per-tick engine probability_up logged in the journal (btc24h-final-average model)
  DV      independent strike-distance/volatility model: Gaussian of the official final-60s average using the Coinbase
          reference + basis anchored at the open (strike - reference at the open) and realised 1-min volatility
          from the 30 Coinbase candles that CLOSED and were RECEIVED before the call time; nothing fitted on outcomes
  AI1     production opening probability (elapsed 0 only)
  KALSHI  Kalshi YES mid at the call time (benchmark; quote must be <= 10 s old)

Usage:
  research_accuracy_frontier.py extract --journal DB --out rows.jsonl
  research_accuracy_frontier.py evaluate --rows rows.jsonl --spec spec.json --out report.json
"""
import argparse
import json
import math
import sqlite3
from datetime import datetime, timedelta, timezone

ELAPSED_MIN = tuple(range(0, 14))
MAX_ROW_LAG_S = 15
MAX_QUOTE_AGE_S = 10
BASIS_SD_USD = 3.0


def ts(s):
    return datetime.fromisoformat(s)


def phi(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def dv_probability(ref, basis, strike, sigma_per_sqrt_s, tau_s):
    """P(final 60 s average >= strike); before the averaging window: Var = s^2 (tau - 60 + 20) + basis var."""
    if tau_s < 60 or sigma_per_sqrt_s is None:
        return None
    var = sigma_per_sqrt_s ** 2 * ((tau_s - 60) + 20.0) + BASIS_SD_USD ** 2
    return phi((ref + basis - strike) / math.sqrt(var))


def candle_sigma(db, when):
    """$ per sqrt(second) from the 30 one-minute closes that closed and were received before `when`."""
    epoch = when.timestamp()
    rows = db.execute("SELECT start, payload, first_received_at FROM btc_candles WHERE start <= ? "
                      "ORDER BY start DESC LIMIT 45", (int(epoch) - 60,)).fetchall()
    closes = {}
    for start, payload, received in rows:
        if start + 60 > epoch or ts(received).timestamp() > epoch or start in closes:
            continue
        try:
            closes[start] = float(json.loads(payload)["close"])
        except (ValueError, KeyError, TypeError):
            continue
    starts = sorted(closes)[-31:]
    rets = [closes[b] - closes[a] for a, b in zip(starts, starts[1:]) if b - a == 60]
    if len(rets) < 20:
        return None
    return math.sqrt(sum(r * r for r in rets) / len(rets) / 60.0)


def row_at(db, ticker, when):
    r = db.execute("SELECT timestamp, probability_up, payload FROM predictions WHERE mode='PUBLIC MARKET DATA' "
                   "AND ticker=? AND timestamp>=? ORDER BY timestamp LIMIT 1", (ticker, when.isoformat())).fetchall()
    # fetchall() finishes the statement so no read snapshot stays open (an open one blocks WAL checkpoints).
    r = r[0] if r else None
    if not r or (ts(r[0]) - when).total_seconds() > MAX_ROW_LAG_S:
        return None
    return r


def complete_rows(path):
    """Rows of markets already extracted with all elapsed minutes (a timed-out run may leave a partial market)."""
    by = {}
    try:
        for line in open(path):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            by.setdefault(r["ticker"], []).append(r)
    except FileNotFoundError:
        return {}
    return {t: rs for t, rs in by.items() if sorted(r["elapsed_min"] for r in rs) == list(ELAPSED_MIN)}


def extract(args):
    db = sqlite3.connect(f"file:{args.journal}?mode=ro", uri=True, timeout=5)
    now = datetime.now(timezone.utc).isoformat()
    opened = db.execute("SELECT b.ticker, o.outcome FROM btc_engine_opening b LEFT JOIN forecast_outcomes o "
                        "ON o.ticker=b.ticker AND o.origin='official' WHERE b.mode='PUBLIC MARKET DATA' "
                        "AND b.cutoff >= ? AND b.closes_at <= ?", (args.since, now)).fetchall()
    markets = db.execute("SELECT b.ticker, b.cutoff, b.closes_at, b.up, o.outcome FROM btc_engine_opening b "
                         "JOIN forecast_outcomes o ON o.ticker=b.ticker AND o.origin='official' "
                         "WHERE b.mode='PUBLIC MARKET DATA' AND b.cutoff >= ? ORDER BY b.cutoff",
                         (args.since,)).fetchall()
    done = complete_rows(args.resume_from) if args.resume_from else {}
    meta = {"extracted_at": now, "since": args.since, "closed_markets_opened": len(opened),
            "closed_markets_with_official_outcome": sum(1 for _, y in opened if y in (0, 1)),
            "closed_markets_without_official_outcome": sorted(t for t, y in opened if y not in (0, 1)),
            "reused_markets": 0, "new_markets": 0, "skipped_not_900s": []}
    with open(args.out, "w") as out:
        for ticker, opens, closes, ai1, y in markets:
            if y not in (0, 1):
                continue
            if ticker in done:
                out.write("".join(json.dumps(r) + "\n" for r in done[ticker]))
                meta["reused_markets"] += 1
                continue
            o, c = ts(opens), ts(closes)
            if (c - o).total_seconds() != 900:
                meta["skipped_not_900s"].append(ticker)
                continue
            buffered = []      # a market is written whole or not at all
            basis = None
            for e in ELAPSED_MIN:
                when = o + timedelta(minutes=e)
                r = row_at(db, ticker, when)
                rec = {"ticker": ticker, "opens_at": opens, "elapsed_min": e, "outcome": y,
                       "ai1": ai1 if e == 0 and isinstance(ai1, (int, float)) and 0 <= ai1 <= 1 else None}
                if r:
                    p = json.loads(r[2])
                    m, ref = p.get("market") or {}, p.get("reference") or {}
                    strike, price = m.get("strike"), ref.get("price")
                    rec["engine"] = r[1] if isinstance(r[1], (int, float)) and 0 <= r[1] <= 1 else None
                    q = (m.get("quotes") or {}).get("up") or {}
                    try:
                        fresh = 0 <= (ts(r[0]) - ts(m["observed_at"])).total_seconds() <= MAX_QUOTE_AGE_S
                    except (KeyError, TypeError, ValueError):
                        fresh = False
                    bid, ask = q.get("bid"), q.get("ask")
                    rec["kalshi"] = ((bid + ask) / 2 if fresh and isinstance(bid, (int, float))
                                     and isinstance(ask, (int, float)) and 0 <= bid <= ask <= 1 else None)
                    if isinstance(strike, (int, float)) and isinstance(price, (int, float)):
                        if basis is None and e == 0:
                            basis = strike - price
                        sigma = candle_sigma(db, ts(r[0]))
                        rec["dv"] = (dv_probability(price, basis, strike, sigma, (c - ts(r[0])).total_seconds())
                                     if basis is not None else None)
                        rec["distance_usd"] = price + (basis or 0) - strike
                buffered.append(json.dumps(rec) + "\n")
            out.write("".join(buffered))
            meta["new_markets"] += 1
    with open(args.out + ".meta.json", "w") as f:
        json.dump(meta, f, indent=1)


def wilson(k, n, z=1.96):
    if not n:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [c - h, c + h]


def calls(rows, model, h):
    sel = [r for r in rows if r[model] >= h or r[model] <= 1 - h]
    right = sum((r[model] >= h) == (r["outcome"] == 1) for r in sel)
    return right, len(sel)


def summary(rows, model, h):
    n = len(rows)
    right, k = calls(rows, model, h)
    brier = sum((r[model] - r["outcome"]) ** 2 for r in rows) / n
    ll = -sum(math.log(max(1e-9, r[model] if r["outcome"] else 1 - r[model])) for r in rows) / n
    return {"threshold": h, "eligible": n, "right": right, "wrong": k - right, "wait": n - k,
            "accuracy": right / k if k else None, "accuracy_ci95": wilson(right, k), "coverage": k / n,
            "brier": brier, "log_loss": ll}


def evaluate(args):
    spec = json.load(open(args.spec))
    rows = [json.loads(x) for x in open(args.rows)]
    grid = spec["threshold_grid"]
    tickers = sorted({r["ticker"] for r in rows}, key=lambda t: next(r["opens_at"] for r in rows if r["ticker"] == t))
    cut = int(len(tickers) * spec["development_fraction"])
    dev_t, test_t = set(tickers[:cut]), set(tickers[cut:])
    report = {"spec": spec, "markets": len(tickers), "development_markets": len(dev_t), "test_markets": len(test_t),
              "test_first_open": min(r["opens_at"] for r in rows if r["ticker"] in test_t), "by_elapsed": {}}
    for e in ELAPSED_MIN:
        models = [m for m in spec["models"] if not (m == "ai1" and e != 0)]
        er = [r for r in rows if r["elapsed_min"] == e and all(isinstance(r.get(m), (int, float)) for m in models)]
        dev = [r for r in er if r["ticker"] in dev_t]
        test = [r for r in er if r["ticker"] in test_t]
        if len(dev) < 50 or len(test) < 50:
            report["by_elapsed"][e] = {"matched": len(er), "status": "INSUFFICIENT"}
            continue
        out = {"matched_dev": len(dev), "matched_test": len(test), "models": {}}
        for m in models:
            mm = {"test_at_0.55": summary(test, m, 0.55), "targets": {}}
            for target in spec["accuracy_targets"]:
                chosen = None
                for h in grid:   # lowest threshold (max coverage) whose DEVELOPMENT accuracy reaches the target
                    right, k = calls(dev, m, h)
                    if k and right / k >= target and k / len(dev) >= spec["minimum_coverage"]:
                        chosen = h
                        break
                if chosen is None:
                    mm["targets"][str(target)] = {"status": "NOT_REACHED_ON_DEVELOPMENT_AT_MIN_COVERAGE"}
                else:
                    t = summary(test, m, chosen)
                    t["status"] = ("SUPPORTED" if t["accuracy_ci95"] and t["accuracy_ci95"][0] >= target
                                   and t["coverage"] >= spec["minimum_coverage"] else "NOT_CONFIRMED_ON_HOLDOUT")
                    mm["targets"][str(target)] = t
            out["models"][m] = mm
        for m in models:
            if m != "kalshi":
                d = [(r[m] - r["outcome"]) ** 2 - (r["kalshi"] - r["outcome"]) ** 2 for r in test]
                mean = sum(d) / len(d)
                sd = math.sqrt(sum((x - mean) ** 2 for x in d) / (len(d) - 1))
                out["models"][m]["test_brier_minus_kalshi"] = {"mean": mean,
                                                               "ci95": [mean - 1.96 * sd / math.sqrt(len(d)),
                                                                        mean + 1.96 * sd / math.sqrt(len(d))]}
        report["by_elapsed"][e] = out
    json.dump(report, open(args.out, "w"), indent=1)


def prospective(args):
    """Apply FROZEN cells (model, elapsed minute, threshold) to markets opening at/after the registered start."""
    spec = json.load(open(args.spec))
    rows = [json.loads(x) for x in open(args.rows)]
    rows = [r for r in rows if r["opens_at"] >= spec["start"]]
    out = {"spec": spec, "markets": len({r["ticker"] for r in rows}), "cells": []}
    for cell in spec["frozen_cells"]:
        er = [r for r in rows if r["elapsed_min"] == cell["elapsed_min"] and isinstance(r.get(cell["model"]), (int, float))]
        res = summary(er, cell["model"], cell["threshold"]) if er else {"eligible": 0}
        if er:
            k = res["right"] + res["wrong"]
            # Reporting only (frozen rule unchanged): coverage over EVERY market in the period (a market with no
            # value at this minute counts as WAIT), and Kalshi on the identical market-minutes.
            res["markets_without_value"] = out["markets"] - len(er)
            res["coverage_all_markets"] = k / out["markets"]
            if cell["model"] != "kalshi":
                both = [r for r in er if isinstance(r.get("kalshi"), (int, float))]
                if both:
                    kr = summary(both, "kalshi", cell["threshold"])
                    mr = summary(both, cell["model"], cell["threshold"])
                    res["kalshi_same_markets"] = {"matched": len(both), "model_accuracy": mr["accuracy"],
                                                  "model_coverage": mr["coverage"], "kalshi_accuracy": kr["accuracy"],
                                                  "kalshi_coverage": kr["coverage"], "model_brier": mr["brier"],
                                                  "kalshi_brier": kr["brier"]}
            lo = res["accuracy_ci95"][0] if res["accuracy_ci95"] else None
            res["status"] = ("INSUFFICIENT_MARKETS" if out["markets"] < spec["minimum_markets"] else
                             "PASS" if res["accuracy"] is not None and res["accuracy"] >= spec["target_accuracy"]
                             and lo is not None and lo >= spec["required_lower_bound"]
                             and res["coverage"] >= spec["minimum_coverage"] else "FAIL")
            res["calls"] = k
        out["cells"].append({**cell, **res})
    json.dump(out, open(args.out, "w"), indent=1)
    print(json.dumps(out["cells"], indent=1))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    x = sub.add_parser("extract"); x.add_argument("--journal", required=True); x.add_argument("--out", required=True)
    x.add_argument("--since", default="", help="only markets whose open (cutoff) is >= this ISO time")
    x.add_argument("--resume-from", default="", help="reuse complete markets from an earlier rows file")
    for name in ("evaluate", "prospective"):
        v = sub.add_parser(name)
        for k in ("--rows", "--spec", "--out"):
            v.add_argument(k, required=True)
    a = ap.parse_args()
    {"extract": extract, "evaluate": evaluate, "prospective": prospective}[a.cmd](a)


if __name__ == "__main__":
    main()
