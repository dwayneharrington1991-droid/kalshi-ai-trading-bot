"""FINAL5-M: can a causal method beat the contemporaneous Kalshi price for the minute-10 settlement forecast?

Research only; the live FINAL 5 MIN rule (Kalshi mid >= 0.55 UP, <= 0.45 DOWN, else WAIT) is not changed.

Data: FRONTIER1 per market-minute rows (BTC KXBTC15M; probabilities of UP from the 8768 engine, the strike-distance
fair-value model "dv", and the Kalshi YES mid with quote <= 10 s old, all observed at the call time).
  * DEV  = FRONTIER1 development split (first 60% of rows.jsonl markets by open). Only the stack is fitted here.
  * HOLD = FRONTIER1 retrospective holdout (last 40%). It was used once before for FRONTIER1's threshold cells, so it
           is a re-used retrospective check, not independent evidence.
  * PROS = FRONTIER1-P prospective rows (markets opening >= 2026-11-30T00:00Z): the fresh check.
Methods (fixed before HOLD/PROS are scored): kalshi (baseline), engine, dv, mean(kalshi, dv), and a logistic stack
on logit(kalshi), logit(dv), logit(engine) fitted on DEV minute 10 only.
Primary: paired Brier(method) - Brier(kalshi) on identical markets, 95% market bootstrap CI. A method "beats the
baseline" only if the PROS CI upper bound < 0 (and HOLD agrees in sign). Secondary: accuracy/coverage under the live
0.55/0.45 rule, accuracy at the baseline's coverage, log loss, calibration deciles.
"""
import argparse
import json
import math
import random

MINUTE = 10
CALL_HI, CALL_LO = 0.55, 0.45
EPS = 1e-4
METHODS = ("kalshi", "engine", "dv", "mean_kalshi_dv", "stack")


def logit(p):
    p = min(1 - EPS, max(EPS, p))
    return math.log(p / (1 - p))


def load(path):
    out = {}
    for line in open(path):
        r = json.loads(line)
        if r.get("elapsed_min") != MINUTE or r.get("outcome") not in (0, 1):
            continue
        if any(not isinstance(r.get(k), (int, float)) for k in ("kalshi", "engine", "dv")):
            continue
        out[r["ticker"]] = r
    return sorted(out.values(), key=lambda r: r["opens_at"])


def all_markets(path):
    seen = {}
    for line in open(path):
        r = json.loads(line)
        seen[r["ticker"]] = r["opens_at"]
    return sorted(seen, key=seen.get)


def fit_stack(rows, iters=3000, lr=0.05, l2=1e-3):
    X = [[1.0, logit(r["kalshi"]), logit(r["dv"]), logit(r["engine"])] for r in rows]
    y = [r["outcome"] for r in rows]
    w = [0.0, 1.0, 0.0, 0.0]
    for _ in range(iters):
        g = [0.0] * 4
        for x, t in zip(X, y):
            p = 1 / (1 + math.exp(-max(-35, min(35, sum(a * b for a, b in zip(w, x))))))
            for j in range(4):
                g[j] += (p - t) * x[j]
        w = [w[j] - lr * (g[j] / len(X) + l2 * w[j] * (j > 0)) for j in range(4)]
    return w


def probs(r, w):
    z = w[0] + w[1] * logit(r["kalshi"]) + w[2] * logit(r["dv"]) + w[3] * logit(r["engine"])
    return {"kalshi": r["kalshi"], "engine": r["engine"], "dv": r["dv"],
            "mean_kalshi_dv": (r["kalshi"] + r["dv"]) / 2, "stack": 1 / (1 + math.exp(-max(-35, min(35, z))))}


def boot_ci(diffs, B=4000, seed=11):
    rnd = random.Random(seed)
    n = len(diffs)
    if n < 2:
        return None
    vals = sorted(sum(diffs[rnd.randrange(n)] for _ in range(n)) / n for _ in range(B))
    return [round(vals[int(.025 * B)], 4), round(vals[int(.975 * B) - 1], 4)]


def wilson(k, n, z=1.96):
    if not n:
        return None
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return [round((c - h) / d, 3), round((c + h) / d, 3)]


def evaluate(rows, w):
    P = [probs(r, w) for r in rows]
    y = [r["outcome"] for r in rows]
    out = {"markets": len(rows)}
    base_brier = [(p["kalshi"] - t) ** 2 for p, t in zip(P, y)]
    base_cov = sum(1 for p in P if p["kalshi"] >= CALL_HI or p["kalshi"] <= CALL_LO) / len(P) if P else 0
    for m in METHODS:
        br = [(p[m] - t) ** 2 for p, t in zip(P, y)]
        ll = [-math.log(max(EPS, p[m] if t else 1 - p[m])) for p, t in zip(P, y)]
        calls = [(p[m] >= .5, t) for p, t in zip(P, y) if p[m] >= CALL_HI or p[m] <= CALL_LO]
        k = sum(c == bool(t) for c, t in calls)
        ranked = sorted(zip(P, y), key=lambda z: -abs(z[0][m] - .5))[:round(base_cov * len(P))]
        k2 = sum((p[m] >= .5) == bool(t) for p, t in ranked)
        cal = {}
        for p, t in zip(P, y):
            b = min(9, int(p[m] * 10))
            c = cal.setdefault(b, [0, 0.0, 0])
            c[0] += 1
            c[1] += p[m]
            c[2] += t
        diffs = [a - b for a, b in zip(br, base_brier)]
        out[m] = {"brier": round(sum(br) / len(br), 4), "log_loss": round(sum(ll) / len(ll), 4),
                  "brier_minus_kalshi": round(sum(diffs) / len(diffs), 4),
                  "brier_minus_kalshi_ci95": boot_ci(diffs) if m != "kalshi" else None,
                  "live_rule_calls": len(calls), "live_rule_correct": k,
                  "live_rule_accuracy": round(k / len(calls), 3) if calls else None,
                  "live_rule_accuracy_wilson95": wilson(k, len(calls)),
                  "live_rule_wait_rate": round(1 - len(calls) / len(P), 3),
                  "accuracy_at_kalshi_coverage": round(k2 / len(ranked), 3) if ranked else None,
                  "calibration_deciles": {f"{b / 10:.1f}": {"n": c[0], "mean_p": round(c[1] / c[0], 3),
                                                            "observed": round(c[2] / c[0], 3)}
                                          for b, c in sorted(cal.items())}}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", required=True)
    ap.add_argument("--prospective", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    order = all_markets(a.rows)
    dev_set = set(order[:int(len(order) * 0.6)])
    rows = load(a.rows)
    dev = [r for r in rows if r["ticker"] in dev_set]
    hold = [r for r in rows if r["ticker"] not in dev_set]
    pros = [r for r in load(a.prospective) if r["opens_at"] >= "2026-11-30T00:00:00+00:00"]
    w = fit_stack(dev)
    rep = {"study": "FINAL5-M minute-10 settlement forecast methods vs the contemporaneous Kalshi price",
           "minute": MINUTE, "stack_weights_dev": [round(v, 4) for v in w],
           "stack_terms": ["intercept", "logit(kalshi)", "logit(dv)", "logit(engine)"],
           "dev": evaluate(dev, w), "holdout_reused": evaluate(hold, w), "prospective": evaluate(pros, w),
           "prospective_first_open": pros[0]["opens_at"] if pros else None,
           "prospective_last_open": pros[-1]["opens_at"] if pros else None}
    open(a.out, "w").write(json.dumps(rep, indent=1))
    for part in ("dev", "holdout_reused", "prospective"):
        print(part, rep[part]["markets"], {m: (rep[part][m]["brier"], rep[part][m]["brier_minus_kalshi_ci95"],
                                                rep[part][m]["live_rule_correct"], rep[part][m]["live_rule_calls"])
                                            for m in METHODS})


if __name__ == "__main__":
    main()
