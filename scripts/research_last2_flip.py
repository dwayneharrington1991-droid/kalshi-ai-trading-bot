"""LAST 2 MIN FLIP - research (BTC only; no alerts, no orders). Retrospective unless run on a registered prospective
window. Question: at 120/90/60/30/15 s before the close, does the side currently LOSING become the official winner?

Official rule (Kalshi market text): YES iff the simple average of the 60 one-second CF Benchmarks BRTI prices before
the close is >= the same 60-second average before the open (the strike). BRTI itself is licensed and not collected;
we use a PROXY: per-second mean of the Coinbase and Kraken mids from the collector, plus a basis anchored at the open
(strike - proxy 60 s average before the open). This is stated in every output.

Terms kept separate at each checkpoint:
  * proxy_cross        the instantaneous proxy price is on the other side of the strike from the open-to-now leader;
  * leader             side favoured by the expected final 60 s average (already-observed part of the window included);
  * official_flip      the official settlement winner differs from the checkpoint leader (the label);
  * p_flip (FLIP-G)    modelled probability the losing side wins: Gaussian model of the remaining unknown part of the
                       settlement average using trailing realised proxy volatility; nothing fitted on outcomes.
                       Var(avg) = s^2 (a + 20) for tau >= 60 (a = tau - 60), s^2 m^3 / 10800 for tau < 60 (m = tau),
                       plus a fixed basis-error variance (BASIS_SD_USD^2, from earlier work: median error ~$2.4).
Usage: research_last2_flip.py OUT.json [--since ISO] [--until ISO]
"""
import argparse
import json
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

HOME = Path.home() / "dual-ai-alerts"
CHECKPOINTS = (120, 90, 60, 30, 15)
BASIS_SD_USD = 3.0
VOL_WINDOW_S = 300
MIN_COVERAGE = 0.95


def phi(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def proxy_series(f, start, end):
    """ts(int second) -> mean of Coinbase and Kraken mids, only seconds where both venues are LIVE."""
    by = {}
    for ts, venue, status, mid in f.execute("SELECT ts, venue, status, mid FROM book_seconds WHERE ts>? AND ts<=?",
                                            (start, end)):
        if status == "LIVE" and mid:
            by.setdefault(int(ts), {})[venue] = mid
    return {t: (v["coinbase"] + v["kraken"]) / 2 for t, v in by.items() if len(v) == 2}


def flip_probability(known_sum, known_n, current, strike, sigma_s, tau):
    """P(UP) of the final 60 s average and the leader/flip split. sigma_s: $ per sqrt(second)."""
    if tau >= 60:
        mean, var = current, sigma_s ** 2 * ((tau - 60) + 20.0)
    else:
        m = tau
        mean = (known_sum + m * current) / 60.0
        var = sigma_s ** 2 * m ** 3 / 10800.0
    var += BASIS_SD_USD ** 2
    p_up = phi((mean - strike) / math.sqrt(var)) if var > 0 else float(mean >= strike)
    leader = "UP" if mean >= strike else "DOWN"
    return leader, min(p_up, 1 - p_up), mean


def market_rows(f, ticker, opens_ts, closes_ts, strike, outcome):
    s = proxy_series(f, opens_ts - 60 - VOL_WINDOW_S, closes_ts)
    pre = [s[t] for t in range(int(opens_ts) - 59, int(opens_ts) + 1) if t in s]
    if len(pre) < 60 * MIN_COVERAGE:
        return [], "open window coverage"
    basis = strike - sum(pre) / len(pre)
    out = []
    for tau in CHECKPOINTS:
        now = int(closes_ts) - tau
        hist = [s.get(t) for t in range(now - VOL_WINDOW_S, now + 1)]
        if sum(v is not None for v in hist) < len(hist) * MIN_COVERAGE or s.get(now) is None:
            out.append({"tau": tau, "excluded": "coverage"})
            continue
        vals = [v for v in hist if v is not None]
        rets = [b - a for a, b in zip(vals, vals[1:])]
        sigma = math.sqrt(sum(r * r for r in rets) / len(rets)) if rets else 0.0
        window_start = int(closes_ts) - 59
        known = [s[t] + basis for t in range(window_start, now + 1) if t in s] if tau < 60 else []
        cur = s[now] + basis
        leader, p_flip, mean = flip_probability(sum(known), len(known), cur, strike, sigma, tau)
        open_leader = "UP" if cur >= strike else "DOWN"
        velocity = (s[now] - s[now - 30]) / 30 if s.get(now - 30) else None
        out.append({"tau": tau, "ticker": ticker, "leader": leader, "p_flip": p_flip,
                    "official_flip": int(outcome != leader), "proxy_cross_vs_leader": int(open_leader != leader),
                    "distance_usd": cur - strike, "expected_final_minus_strike": mean - strike,
                    "sigma_usd_sqrt_s": sigma, "velocity_usd_s": velocity, "known_seconds": len(known)})
    return out, None


def evaluate(rows):
    res = {}
    for tau in CHECKPOINTS:
        r = [x for x in rows if x.get("tau") == tau and "excluded" not in x]
        n = len(r)
        if not n:
            res[tau] = {"n": 0}
            continue
        y = [x["official_flip"] for x in r]
        p = [x["p_flip"] for x in r]
        base = sum(y) / n
        brier = sum((pi - yi) ** 2 for pi, yi in zip(p, y)) / n
        ll = -sum(yi * math.log(max(pi, 1e-6)) + (1 - yi) * math.log(max(1 - pi, 1e-6)) for pi, yi in zip(p, y)) / n
        bins = {}
        for pi, yi in zip(p, y):
            b = bins.setdefault(min(4, int(pi * 10)), [0, 0.0, 0])
            b[0] += 1; b[1] += pi; b[2] += yi
        alerts = [(pi, yi) for pi, yi in zip(p, y) if pi >= 0.3]
        res[tau] = {"n": n, "flips": sum(y), "flip_rate": base, "brier_flipg": brier, "brier_constant_rate": base * (1 - base),
                    "log_loss_flipg": ll, "mean_p_flip": sum(p) / n,
                    "calibration": [{"bin": f"{k / 10:.1f}-{(k + 1) / 10 if k < 4 else 0.5:.1f}", "n": v[0],
                                     "mean_p": v[1] / v[0], "flip_rate": v[2] / v[0]} for k, v in sorted(bins.items())],
                    "p_ge_0.3": {"n": len(alerts), "flips": sum(yi for _, yi in alerts),
                                 "flip_recall": (sum(yi for _, yi in alerts) / sum(y)) if sum(y) else None},
                    "excluded": sum(1 for x in rows if x.get("tau") == tau and "excluded" in x)}
    return res


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("out"); ap.add_argument("--since"); ap.add_argument("--until")
    args = ap.parse_args()
    a = sqlite3.connect(f"file:{HOME / 'sent.sqlite3'}?mode=ro", uri=True)
    f = sqlite3.connect(f"file:{HOME / 'orderbook_research.sqlite3'}?mode=ro", uri=True, timeout=5)
    outcome = {t: o for t, o in a.execute("SELECT ticker, outcome FROM outcomes7") if o in ("UP", "DOWN")}
    first = f.execute("SELECT min(ts) FROM book_seconds").fetchone()[0]
    rows, skipped = [], {}
    for t, opens, closes, strike in a.execute("SELECT ticker, opens_at, closes_at, threshold FROM minute6 ORDER BY opens_at"):
        o, c = datetime.fromisoformat(opens).timestamp(), datetime.fromisoformat(closes).timestamp()
        if t not in outcome or not isinstance(strike, (int, float)) or o - 60 - VOL_WINDOW_S < first:
            continue
        if (args.since and opens < args.since) or (args.until and opens >= args.until):
            continue
        r, why = market_rows(f, t, o, c, strike, outcome[t])
        if why:
            skipped[why] = skipped.get(why, 0) + 1
        rows += r
    res = {"kind": "RESEARCH (retrospective unless the window is a registered prospective one)",
           "reference": "PROXY for CF Benchmarks BRTI: mean Coinbase/Kraken mid + open-anchored basis; BRTI not collected",
           "generated_at": datetime.now(timezone.utc).isoformat(), "markets": len({r["ticker"] for r in rows if "ticker" in r}),
           "skipped": skipped, "by_checkpoint": evaluate(rows)}
    Path(args.out).write_text(json.dumps(res, indent=1))
    Path(args.out).with_suffix(".rows.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(json.dumps({k: res[k] for k in ("markets", "skipped")}))


if __name__ == "__main__":
    main()
