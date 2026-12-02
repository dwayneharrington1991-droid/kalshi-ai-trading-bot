"""Complementarity / ablation of feature families (research; train Dec 1 -> validate Dec 2, research_xex labels).

Families: MOM (BASE Kalshi momentum), CHART (CANDLES+CHART2), PRESSURE (FLOW+TOXICITY+DEPTH2), REVERSAL
(REGIME+ANTICIP), CROSS (COINBASE+KRAKEN+ALTS+LAG). For each horizon:
  * each family alone, MOM + each family (add-one), ALL, and ALL minus each family (leave-one-out);
  * paired validation Brier difference vs MOM alone with a market-clustered bootstrap CI (negative = better);
  * accuracy/coverage/net at the research_xex 40% coverage rule.
A family is "complementary" only if adding it lowers validation Brier with the CI entirely below zero.
"""
import argparse
import json
import random
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_xex as rx  # noqa: E402

G = rx.GROUPS
FAM = {"MOM": G["BASE"], "CHART": G["CANDLES"] + G["CHART2"], "PRESSURE": G["FLOW"] + G["TOXICITY"] + G["DEPTH2"],
       "REVERSAL": G["REGIME"] + [c for c in G["ANTICIP"] if c not in G["BASE"]],
       "CROSS": G["COINBASE"] + G["KRAKEN"] + G["ALTS"] + G["LAG"]}


def uniq(cols):
    out = []
    for c in cols:
        if c not in out:
            out.append(c)
    return out


def brier_by_market(train, val, cols, h):
    tr = [s for s in train if s["labels"].get(h) in ("UP", "DOWN")]
    vv = [s for s in val if s["labels"].get(h) in ("UP", "DOWN")]
    model = rx.fit(rx.matrix(tr, cols), np.array([s["labels"][h] == "UP" for s in tr], float))
    p = model(rx.matrix(vv, cols))
    out = {}
    for s, pi in zip(vv, p):
        out.setdefault(s["ticker"], []).append(float((pi - (s["labels"][h] == "UP")) ** 2))
    return out


def paired_ci(a, b, B=2000, seed=11):
    keys = [k for k in a if k in b]
    rnd, vals = random.Random(seed), []
    for _ in range(B):
        s = n = 0.0
        for _k in keys:
            k = keys[rnd.randrange(len(keys))]
            s += sum(x - y for x, y in zip(a[k], b[k]))
            n += len(a[k])
        vals.append(s / n)
    vals.sort()
    mean = sum(sum(x - y for x, y in zip(a[k], b[k])) for k in keys) / sum(len(a[k]) for k in keys)
    return round(mean, 5), [round(vals[int(.025 * B)], 5), round(vals[int(.975 * B) - 1], 5)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kalshi", nargs="+", required=True)
    ap.add_argument("--books", nargs="+", required=True)
    ap.add_argument("--cross", nargs="+", required=True)
    ap.add_argument("--split", default="2026-12-02T00:00:00+00:00")
    ap.add_argument("--val-end", default="2026-12-02T03:30:00+00:00")
    ap.add_argument("--deriv-snap", nargs="*", default=[])
    ap.add_argument("--deriv-liq", nargs="*", default=[])
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    if a.deriv_snap:
        rx.load_deriv(a.deriv_snap, a.deriv_liq)
        FAM["DERIV"] = G["DERIV"]
    ss = rx.build(a.kalshi, rx.load_books(a.books), rx.load_cross(a.cross))
    train = [s for s in ss if s["opens"] < a.split]
    # protected prospective windows (XEX-TOX from 03:30Z Dec 2, XEX-CHART2 from 16:30Z) are never used for selection
    val = [s for s in ss if a.split <= s["opens"] < a.val_end]
    allc = uniq(sum(FAM.values(), []))
    sets = {"MOM": FAM["MOM"]}
    for f in FAM:
        if f != "MOM":
            sets[f] = FAM[f]
            sets["MOM+" + f] = uniq(FAM["MOM"] + FAM[f])
    sets["ALL"] = allc
    for f in FAM:
        sets["ALL-" + f] = [c for c in allc if c not in FAM[f]]
    rep = {"study": "feature-family complementarity / ablation (research)", "train": len(train), "val": len(val),
           "families": FAM, "horizons": {}}
    for h in rx.HORIZONS:
        base = brier_by_market(train, val, sets["MOM"], h)
        allb = brier_by_market(train, val, sets["ALL"], h)
        res = {}
        for name, cols in sets.items():
            e = rx.evaluate(train, val, cols, h) or {}
            bm = brier_by_market(train, val, cols, h)
            res[name] = {"accuracy": e.get("accuracy"), "coverage": e.get("coverage"), "brier": e.get("brier"),
                         "net5": (e.get("buy_calls_net_per_signal_by_delay") or {}).get(5),
                         "brier_minus_MOM": paired_ci(bm, base)}
            if name.startswith("ALL-"):
                res[name]["brier_minus_ALL"] = paired_ci(bm, allb)
        rep["horizons"][str(h)] = res
        print(h, {k: (v["accuracy"], v["brier"], v["brier_minus_MOM"][1]) for k, v in res.items()}, flush=True)
    Path(a.out).write_text(json.dumps(rep, indent=1))


if __name__ == "__main__":
    main()
