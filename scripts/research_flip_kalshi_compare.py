"""FLIP1-K: the Kalshi comparison FLIP1's spec reserved ("reported where coverage allows"), plus a pre-declared
economic check. Research only; FLIP1's frozen model, spec, markets and pass rule are untouched (this script only
reads FLIP1's own prospective rows and the last-2-minute Kalshi quote capture).

Kalshi-implied flip probability at a checkpoint = mid of the TRAILING side's executable bid/ask from the latest
captured quote received at or before the checkpoint and at most 2 s old (YES ask = 1 - NO bid; NO ask = 1 - YES bid).
Brier comparison is paired on identical (market, checkpoint) pairs with a market-clustered bootstrap.

Economic rule (declared in this file before it was run): at a checkpoint, buy 1 trailing-side contract at its
executable ask if FLIP-G p_flip > ask + taker fee and the displayed size >= 1; it pays $1 if the official outcome
flips. Net is reported per signal with a market-clustered CI. No fill simulation beyond the displayed ask.
"""
import argparse
import json
import math
import random
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_scalp as sc  # noqa: E402

MAX_AGE_S = 2.0


def quote_at(db, ticker, closes, tau):
    t = closes - tau
    r = db.execute("SELECT received_ts, yes_bid, yes_bid_size, no_bid, no_bid_size FROM last2_quotes "
                   "WHERE ticker=? AND received_ts<=? AND error IS NULL ORDER BY received_ts DESC LIMIT 1",
                   (ticker, t)).fetchone()
    if not r or t - r[0] > MAX_AGE_S:
        return None
    return {"yes_bid": r[1], "yes_bid_size": r[2], "no_bid": r[3], "no_bid_size": r[4]}


def trailing_book(q, leader):
    """(bid, ask, ask_size) of the trailing contract."""
    if leader == "UP":          # trailing = NO: NO bid; NO ask = 1 - YES bid (size of the YES bid)
        bid, ask, size = q["no_bid"], (None if q["yes_bid"] is None else 1 - q["yes_bid"]), q["yes_bid_size"]
    else:                       # trailing = YES
        bid, ask, size = q["yes_bid"], (None if q["no_bid"] is None else 1 - q["no_bid"]), q["no_bid_size"]
    return bid, ask, size


def boot(pm, B=2000, seed=5):
    keys = list(pm)
    if len(keys) < 5:
        return None
    rnd = random.Random(seed)
    vals = []
    for _ in range(B):
        a = n = 0.0
        for _k in keys:
            x = pm[keys[rnd.randrange(len(keys))]]
            a += x[0]
            n += x[1]
        vals.append(a / n if n else 0.0)
    vals.sort()
    return [round(vals[int(.025 * B)], 5), round(vals[int(.975 * B) - 1], 5)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", required=True)
    ap.add_argument("--quotes", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    db = sqlite3.connect(f"file:{a.quotes}?mode=ro", uri=True)
    closes = dict(db.execute("SELECT ticker, MAX(closes_ts) FROM last2_quotes GROUP BY ticker").fetchall())
    by = {}
    for line in open(a.rows):
        r = json.loads(line)
        if not isinstance(r, dict) or "ticker" not in r or "tau" not in r or r["ticker"] not in closes:
            continue
        q = quote_at(db, r["ticker"], closes[r["ticker"]], r["tau"])
        if q is None:
            continue
        bid, ask, size = trailing_book(q, r["leader"])
        if bid is None or ask is None or not 0 <= bid <= ask <= 1:
            continue
        by.setdefault(r["tau"], []).append((r, bid, ask, size))
    rep = {"study": "FLIP1-K Kalshi comparison + pre-declared economics (research only)", "max_quote_age_s": MAX_AGE_S,
           "by_checkpoint": {}}
    for tau, items in sorted(by.items(), reverse=True):
        diff_pm, sig_pm = {}, {}
        bf = bk = 0.0
        signals = wins = 0
        net_sum = 0.0
        for r, bid, ask, size in items:
            y = r["official_flip"]
            pk = (bid + ask) / 2
            df = (r["p_flip"] - y) ** 2 - (pk - y) ** 2
            bf += (r["p_flip"] - y) ** 2
            bk += (pk - y) ** 2
            x = diff_pm.setdefault(r["ticker"], [0.0, 0])
            x[0] += df
            x[1] += 1
            fee = sc.fee(ask, 1)
            if ask > 0 and size is not None and size >= 1 and r["p_flip"] > ask + fee:
                net = (1.0 if y else 0.0) - ask - fee
                signals += 1
                wins += y
                net_sum += net
                s = sig_pm.setdefault(r["ticker"], [0.0, 0])
                s[0] += net
                s[1] += 1
        n = len(items)
        rep["by_checkpoint"][str(tau)] = {
            "n": n, "flips": sum(r["official_flip"] for r, *_ in items),
            "brier_flipg": round(bf / n, 5), "brier_kalshi_mid": round(bk / n, 5),
            "brier_flipg_minus_kalshi": round((bf - bk) / n, 5), "diff_ci95_markets": boot(diff_pm),
            "economic_signals": signals, "economic_wins": wins,
            "net_per_signal": round(net_sum / signals, 4) if signals else None,
            "net_ci95_markets": boot(sig_pm) if signals >= 5 else None}
    Path(a.out).write_text(json.dumps(rep, indent=1))
    for tau, v in rep["by_checkpoint"].items():
        print(tau, v)


if __name__ == "__main__":
    main()
