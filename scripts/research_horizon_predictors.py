"""HZN-P: which causal rule best predicts each contract's executable bid direction 2/3/4/5 minutes ahead?

Research only (the installed 8770 shadow forecaster is not changed by this script). Labels mirror
scripts/scalp_horizons.labels: decision on a 30 s grid; bid now must be executable (size >= 1); the outcome is the
first fresh quote at/after decision + h (within 4 s, before close) with an executable bid; direction UP/DOWN/FLAT.
A directional call is correct only if the bid moved that way; an unchanged bid counts as wrong.

Rules (all causal):
  MOM30   sign of the side's bid change over the last 30 s (the installed bid-direction-v1 rule)
  BTC30   sign of the Coinbase reference change over the last 30 s (UP contract follows BTC, DOWN the opposite)
  FAIR    sign of (fair value - mid) for the side, fair = research_scalp strike-distance/volatility model
  FAIR+t  FAIR only when |fair - mid| >= t (else WAIT); t chosen on TRAIN for the best accuracy with >= 25% coverage
  AGREE   FAIR and BTC30 agree (else WAIT)
Data: DEV (SCALP1 development markets, SCALP1 TEST refused) split 2/3 TRAIN, 1/3 VALIDATION; FRESH = any other
supplied markets outside the TEST window.
"""
import argparse
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_scalp as sc  # noqa: E402
from research_scalp3_tpx import markets, TEST_START  # noqa: E402  (TEST guard)

HORIZONS = (120, 180, 240, 300)
GRID, TOL = 30.0, 4.0
THRESHOLDS = (0.0, 0.01, 0.02, 0.03, 0.05, 0.08, 0.12, 0.2, 0.3, 0.5)
RULES = ("MOM30", "BTC30", "FAIR", "AGREE", "MOM15", "MOM60", "MOM120", "MOM30M", "MAB", "TFI15", "TFI1M", "DEPTH", "M120F")


def bid_at(rows, times, t, side, until):
    k = sc.first_fresh_from(rows, times, t, min(t + TOL, until), lambda r: True)
    if k is None:
        return None
    r = rows[k]
    b, s = r[sc.SIDES[side][2]], r[sc.SIDES[side][3]]
    return b if b is not None and s is not None and s >= 1 else None


def direction(x):
    return "UP" if x > 1e-8 else "DOWN" if x < -1e-8 else "FLAT"


def samples(paths, lo=None, hi=None):
    out = []
    for m in markets(paths, lo, hi):
        rows = m["rows"]
        if len(rows) < 100:
            continue
        times = [r["t"] for r in rows]
        d = GRID
        while d + min(HORIZONS) < 899:
            i = sc.last_at_or_before(times, d)
            if i < 0 or not sc.fresh(rows[i]):
                d += GRID
                continue
            j = sc.last_at_or_before(times, d - 30)
            f_up = sc.decision_features(m, rows, times, d, "UP")
            ref_now = sc.observed_ref(rows[i], d - times[i])
            ref_then = sc.observed_ref(rows[j], d - 30 - times[j]) if j >= 0 and d - 30 - times[j] <= TOL else None
            btc = direction(ref_now - ref_then) if ref_now is not None and ref_then is not None else None
            for side in sc.SIDES:
                r = rows[i]
                bid, bsz = r[sc.SIDES[side][2]], r[sc.SIDES[side][3]]
                if bid is None or bsz is None or bsz < 1:
                    continue
                prev = rows[j] if j >= 0 and d - 30 - times[j] <= TOL else None
                pb = prev[sc.SIDES[side][2]] if prev else None
                pbs = prev[sc.SIDES[side][3]] if prev else None
                mom = direction(bid - pb) if pb is not None and pbs is not None and pbs >= 1 else None
                deltas = {}
                for lb in (15, 60, 120):
                    jj = sc.last_at_or_before(times, d - lb)
                    rr = rows[jj] if jj >= 0 and d - lb - times[jj] <= TOL else None
                    b0 = rr[sc.SIDES[side][2]] if rr else None
                    deltas[lb] = None if b0 is None or not (rr[sc.SIDES[side][3]] or 0) >= 1 else round(bid - b0, 4)
                deltas[30] = None if mom is None else round(bid - pb, 4)
                mid = sc.mid(r, side)
                fair = None if f_up is None or f_up.get("fair") is None else (
                    f_up["fair"] if side == "UP" else 1 - f_up["fair"])
                gap = None if fair is None or mid is None else fair - mid
                s_btc = None if btc in (None, "FLAT") else (btc if side == "UP" else ("DOWN" if btc == "UP" else "UP"))
                labels = {}
                for h in HORIZONS:
                    if d + h >= 899:
                        continue
                    fb = bid_at(rows, times, d + h, side, 899)
                    labels[h] = None if fb is None else direction(fb - bid)
                out.append({"ticker": m["ticker"], "opens": m["opens_at"], "d": d, "side": side,
                            "mom": mom, "btc": s_btc, "gap": gap, "deltas": deltas, "bid": bid, "labels": labels,
                            "tfi15": r.get("micro_15s_trade_flow_imbalance"), "tfi1m": r.get("micro_1m_trade_flow_imbalance"),
                            "dimb": r.get("micro_15s_depth_imbalance"),
                            "sgn": 1 if side == "UP" else -1})
            d += GRID
    return out


def predict(s, rule, t=0.0):
    if rule == "MOM30":
        return s["mom"] if s["mom"] in ("UP", "DOWN") else "WAIT"
    if rule == "MOM30M":
        rule = "MOM30"
        x = s["deltas"].get(30)
        return "WAIT" if x is None or abs(x) < max(t, 1e-9) else ("UP" if x > 0 else "DOWN")
    if rule.startswith("MOM"):   # MOM<lb>  with magnitude >= t dollars
        x = s["deltas"].get(int(rule[3:]))
        return "WAIT" if x is None or abs(x) < max(t, 1e-9) else ("UP" if x > 0 else "DOWN")
    if rule in ("TFI15", "TFI1M", "DEPTH"):   # Coinbase executed-flow / book imbalance, side-signed, |x| >= t
        x = s[{"TFI15": "tfi15", "TFI1M": "tfi1m", "DEPTH": "dimb"}[rule]]
        if x is None or abs(x) < max(t, 1e-9):
            return "WAIT"
        return "UP" if x * s["sgn"] > 0 else "DOWN"
    if rule == "M120F":   # MOM120 >= 12c confirmed by 1-minute Coinbase executed flow in the same direction
        m = predict(s, "MOM120", 0.12)
        x = s["tfi1m"]
        return m if m != "WAIT" and x is not None and (x * s["sgn"] > 0) == (m == "UP") else "WAIT"
    if rule.startswith("MAB"):   # MOM30 with magnitude >= t AND BTC30 agrees
        x = s["deltas"].get(30)
        m = "WAIT" if x is None or abs(x) < max(t, 1e-9) else ("UP" if x > 0 else "DOWN")
        return m if m != "WAIT" and m == s["btc"] else "WAIT"
    if rule == "BTC30":
        return s["btc"] or "WAIT"
    fair = None if s["gap"] is None or abs(s["gap"]) < max(t, 1e-9) else ("UP" if s["gap"] > 0 else "DOWN")
    if rule == "FAIR":
        return fair or "WAIT"
    if rule == "AGREE":
        return fair if fair and fair == s["btc"] else "WAIT"
    raise ValueError(rule)


def score(ss, rule, t=0.0):
    out = {}
    for h in HORIZONS:
        c = w = wait = flat_actual = valid = 0
        for s in ss:
            a = s["labels"].get(h)
            if a is None:
                continue
            valid += 1
            p = predict(s, rule, t)
            flat_actual += a == "FLAT"
            if p == "WAIT":
                wait += 1
            elif p == a:
                c += 1
            else:
                w += 1
        n = c + w
        acc = c / n if n else None
        lo = None
        if n:
            z = 1.96
            dd = 1 + z * z / n
            lo = (acc + z * z / (2 * n) - z * math.sqrt(acc * (1 - acc) / n + z * z / (4 * n * n))) / dd
        out[str(h)] = {"valid": valid, "calls": n, "correct": c, "wrong": w, "wait": wait,
                       "accuracy": round(acc, 3) if acc is not None else None,
                       "wilson_lo": round(lo, 3) if lo is not None else None,
                       "coverage": round(n / valid, 3) if valid else None,
                       "actual_flat_rate": round(flat_actual / valid, 3) if valid else None}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dev", nargs="+", required=True)
    ap.add_argument("--fresh", nargs="+", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    dev = samples(a.dev, None, TEST_START)
    opens = sorted({s["opens"] for s in dev})
    cut = opens[int(len(opens) * 2 / 3)]
    train = [s for s in dev if s["opens"] < cut]
    val = [s for s in dev if s["opens"] >= cut]
    fresh = samples(a.fresh, TEST_START.replace("24T09:45", "30T00:00"), None)
    best_t = {}
    for rule in ("FAIR", "AGREE", "MOM15", "MOM60", "MOM120", "MOM30M", "MAB", "TFI15", "TFI1M", "DEPTH"):
        cands = []
        for t in THRESHOLDS:
            sc_ = score(train, rule, t)
            accs = [v["accuracy"] for v in sc_.values() if v["accuracy"] is not None and v["coverage"] >= .25]
            if len(accs) == len(HORIZONS):
                cands.append((sum(accs) / len(accs), t))
        best_t[rule] = max(cands)[1] if cands else 0.0
    rep = {"study": "HZN-P 2-5 minute bid-direction predictors (research)", "split_open": cut,
           "train_markets": len({s['ticker'] for s in train}), "validation_markets": len({s['ticker'] for s in val}),
           "fresh_markets": len({s['ticker'] for s in fresh}),
           "thresholds_chosen_on_train": best_t, "results": {}}
    for name, ss in (("train", train), ("validation", val), ("fresh", fresh)):
        rep["results"][name] = {r: score(ss, r, best_t.get(r, 0.0)) for r in RULES}
        rep["results"][name]["FAIR_all"] = score(ss, "FAIR", 0.0)
    Path(a.out).write_text(json.dumps(rep, indent=1))
    for name in ("validation", "fresh"):
        print("==", name, rep[f"{name}_markets" if name != "validation" else "validation_markets"])
        for r, v in rep["results"][name].items():
            print(f"  {r:9s}", "  ".join(f"{h}s {x['correct']}/{x['calls']}={x['accuracy']} cov {x['coverage']}"
                                         for h, x in v.items()))
    print("thresholds", best_t)


if __name__ == "__main__":
    main()
