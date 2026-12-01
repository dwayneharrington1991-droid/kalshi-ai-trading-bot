"""Causal 2/3/4/5 minute Kalshi contract-price direction research.

OFFLINE / PAPER ONLY. Not an order signal or calibrated probability model.
Consumes markets already exported by research_scalp.py; no network calls,
credentials, live service imports, Telegram notices, or trading endpoints.

A prediction is made from observations at or before its decision time. Each
prediction is immutable within this analysis. Scoring requires a *separate*
fresh bid observation available at the exact horizon, not a stale last price.
Missing outcomes stay UNVERIFIABLE, never silently scored as correct.
"""
import argparse
import gzip
import json
import math
from bisect import bisect_right

HORIZONS = (120, 180, 240, 300)
SIDES = {"UP": ("ub", "ua", "ubs", "uas"),
         "DOWN": ("db", "da", "dbs", "das")}
STALE_S = 5.0
LOOKBACK_S = 30.0
GRID_S = 30
MIN_MOVE = 0.02  # fixed *exploratory* threshold; not tuned or validated
SCHEMA = "scalp-2to5m-causal-research-v1"


def finite(v, lo=0.0, hi=1.0):
    return type(v) in (float, int) and math.isfinite(v) and lo <= v <= hi


def observed(rows, times, when, side, *, max_age=STALE_S):
    """Last eligible quote observed BY when; never reaches into the future."""
    i = bisect_right(times, when) - 1
    if i < 0:
        return None
    row = rows[i]
    bid_key, ask_key, bid_size_key, ask_size_key = SIDES[side]
    bid, ask = row.get(bid_key), row.get(ask_key)
    if (not finite(row.get("t"), 0, 900) or when - row["t"] > max_age
            or not finite(row.get("quote_age"), 0, max_age)
            or not finite(bid) or not finite(ask) or bid >= ask
            or not finite(row.get(bid_size_key), 1, float("inf"))
            or not finite(row.get(ask_size_key), 1, float("inf"))):
        return None
    return {"t": row["t"], "bid": bid, "ask": ask,
            "bid_size": row[bid_size_key], "ask_size": row[ask_size_key]}


def forecasts(market, decision_t, *, min_move=MIN_MOVE):
    """One immutable forecast record per side/horizon using ONLY past rows.

    A raw 30s bid-momentum baseline, not a trained AI and not a validated
    profitable signal. No numeric confidence is emitted.
    """
    rows = market.get("rows") or []
    ticker = market.get("ticker")
    if not isinstance(ticker, str) or not ticker.startswith("KXBTC15M-"):
        raise ValueError("BTC 15-minute market ticker required")
    if not (0 <= decision_t < 900):
        raise ValueError("decision must occur during the 15-minute market")
    history = [r for r in rows if finite(r.get("t"), 0, decision_t)]
    history.sort(key=lambda r: r["t"])
    times = [r["t"] for r in history]
    result = []
    for side in SIDES:
        curr = observed(history, times, decision_t, side)
        prev = observed(history, times, decision_t - LOOKBACK_S, side) if decision_t >= LOOKBACK_S else None
        momentum = None if curr is None or prev is None else curr["bid"] - prev["bid"]
        for h in HORIZONS:
            direction = "WAIT"
            if (curr and prev and decision_t + h < 900 and
                    momentum is not None and abs(momentum) >= min_move):
                direction = "RISE" if momentum > 0 else "FALL"
            result.append({"schema": SCHEMA, "ticker": ticker, "side": side,
                           "decision_t": decision_t, "horizon_s": h,
                           "target_t": decision_t + h,
                           "direction": direction, "confidence": None,
                           "current_bid": curr["bid"] if curr else None,
                           "current_ask": curr["ask"] if curr else None,
                           "momentum_30s": momentum,
                           "status": "PAPER_UNVALIDATED"})
    return result


def score(records, market):
    """Score independent matured decisions, without rewriting their forecasts."""
    rows = sorted((r for r in market.get("rows", []) if finite(r.get("t"), 0, 900)),
                  key=lambda r: r["t"])
    times = [r["t"] for r in rows]
    out = []
    for rec in records:
        if rec["ticker"] != market["ticker"] or rec["side"] not in SIDES:
            raise ValueError("prediction/market mismatch")
        outcome = "WAIT" if rec["direction"] == "WAIT" else "UNVERIFIABLE"
        final_bid = None
        if rec["direction"] != "WAIT" and rec["target_t"] < 900:
            quote = observed(rows, times, rec["target_t"], rec["side"])
            if quote is not None:
                final_bid = quote["bid"]
                delta = final_bid - rec["current_bid"]
                actual = "RISE" if delta > 0 else "FALL" if delta < 0 else "FLAT"
                outcome = "CORRECT" if actual == rec["direction"] else "WRONG"
        out.append({**rec, "outcome": outcome, "bid_at_horizon": final_bid})
    return out


def audit(export_path):
    """Retrospective diagnostic only; does NOT establish prospective accuracy."""
    counts = {(side, h): {"correct": 0, "wrong": 0, "wait": 0, "unverifiable": 0}
              for side in SIDES for h in HORIZONS}
    seen = set()
    markets = 0
    with gzip.open(export_path, "rt", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            m = json.loads(line)
            ticker = m.get("ticker")
            if ticker in seen:
                raise ValueError("duplicate market in export")
            seen.add(ticker)
            keys = m["cols"]
            rows = [{k: value for k, value in zip(keys, row)} for row in m["rows"]]
            market = {"ticker": ticker, "rows": rows}
            markets += 1
            for t in range(60, 600, GRID_S):
                for rec in score(forecasts(market, t), market):
                    key = (rec["side"], rec["horizon_s"])
                    counts[key][rec["outcome"].lower()] += 1
    results = {}
    for (side, h), c in counts.items():
        n = c["correct"] + c["wrong"]
        total = n + c["wait"] + c["unverifiable"]
        results[f"{side}_{h}s"] = {**c, "accuracy": c["correct"] / n if n else None,
                                  "coverage": n / total if total else None}
    return {"schema": SCHEMA, "validation": "RETROSPECTIVE_ONLY_NOT_FOR_TRADING",
            "markets": markets, "threshold": MIN_MOVE, "horizons_s": list(HORIZONS),
            "results": results}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--export", required=True, help="research_scalp gzip JSONL export")
    p.add_argument("--out", required=True, help="create-only JSON report path")
    a = p.parse_args()
    result = audit(a.export)
    with open(a.out, "x", encoding="utf-8") as f:
        json.dump(result, f, indent=2, allow_nan=False)
        f.write("\n")


if __name__ == "__main__":
    main()
