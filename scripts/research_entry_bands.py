"""Unconditional entry-band study on the private dev bundle (Dec 1 00:00Z - Dec 2 03:30Z, 107 markets).
Entry: decision every 30 s per side while >= 60 s remain; executed at the first fresh ask (quote_age <= 10 s,
size >= 1) at or after decision + delay. Band = executed ask. Exit: first fresh bid (size >= 1) whose after-fee net
reaches the objective within min(300 s, close - 10 s); otherwise the last fresh bid in the window (window end).
No model: this is the base rate of each band that any model must beat."""
import gzip, json, sys, random
from bisect import bisect_left
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
import research_scalp as sc
B = sys.argv[1]
DELAYS, OBJ = (0, 3, 5, 10, 15), (0.01, 0.03, 0.05, 0.08, 0.12)
def band(a):
    c = round(a * 100, 1)
    return "1-20" if c <= 20 else "21-40" if c <= 40 else "41-50" if c <= 50 else "51-65" if c <= 65 else "66-70" if c <= 70 else "71+"
res = {}   # (band, delay, obj) -> list of (market, net, hit, t_hit)
nm = 0
for line in gzip.open(__import__("os").path.join(B, "kalshi.jsonl.gz"), "rt"):
    m = json.loads(line); nm += 1
    ci = {c: i for i, c in enumerate(m["cols"])}
    fm = m.get("fee_multiplier", 1.0)
    rows = [r for r in m["rows"] if r[ci["quote_age"]] is not None and r[ci["quote_age"]] <= 10]
    ts = [r[ci["t"]] for r in rows]
    for side, (ak, asz, bk, bsz) in sc.SIDES.items():
        for dec in range(15, 900 - 60, 30):
            for d in DELAYS:
                k = bisect_left(ts, dec + d)
                while k < len(rows) and (rows[k][ci[ak]] is None or (rows[k][ci[asz]] or 0) < 1 or not 0 < rows[k][ci[ak]] < 1):
                    k += 1
                if k >= len(rows) or ts[k] > dec + d + 10:
                    continue
                entry, t0 = rows[k][ci[ak]], ts[k]
                end = min(t0 + 300, 890)
                path = [(ts[j], rows[j][ci[bk]]) for j in range(k + 1, len(rows)) if ts[j] <= end
                        and rows[j][ci[bk]] is not None and (rows[j][ci[bsz]] or 0) >= 1]
                for o in OBJ:
                    hit = next(((t, b) for t, b in path if sc.exit_net(b, entry, fm) >= o - 1e-9), None)
                    if hit:
                        net, th = sc.exit_net(hit[1], entry, fm), hit[0] - t0
                    elif path:
                        net, th = sc.exit_net(path[-1][1], entry, fm), None
                    else:
                        continue          # no executable exit observed: not scored (reported as unscored)
                    res.setdefault((band(entry), d, o), []).append((m["ticker"], net, hit is not None, th))
def summ(v):
    nets = [x[1] for x in v]; w = [n for n in nets if n > 0]; l = [n for n in nets if n <= 0]
    mk = {}
    for x in v: mk.setdefault(x[0], []).append(x[1])
    keys = list(mk); rnd = random.Random(7); boots = []
    for _ in range(400):
        s = [n for kk in (rnd.choice(keys) for _ in keys) for n in mk[kk]]
        boots.append(sum(s) / len(s))
    boots.sort()
    th = sorted(x[3] for x in v if x[3] is not None)
    return {"n": len(v), "markets": len(mk), "profitable_pct": round(100 * len(w) / len(v), 1),
            "hit_pct": round(100 * sum(x[2] for x in v) / len(v), 1),
            "avg_win_c": round(100 * sum(w) / len(w), 1) if w else None, "avg_loss_c": round(100 * sum(l) / len(l), 1) if l else None,
            "net_c": round(100 * sum(nets) / len(nets), 2), "ci95_c": [round(100 * boots[10], 2), round(100 * boots[389], 2)],
            "median_t_hit_s": th[len(th) // 2] if th else None}
out = {f"{b}|{d}|{int(o*100)}": summ(v) for (b, d, o), v in sorted(res.items())}
json.dump({"markets": nm, "cells": out}, open(sys.argv[2] if len(sys.argv) > 2 else "band_sim.json", "w"), indent=0)
print("markets", nm)
for b in ("1-20", "21-40", "41-50", "51-65", "66-70", "71+"):
    for o in OBJ:
        r = [out.get(f"{b}|{d}|{int(o*100)}") for d in DELAYS]
        print(f"{b:6} +{int(o*100):2d}c  " + "  ".join(f"d{d}:{x['net_c']:+6.2f}c p{x['profitable_pct']:4.1f}% n{x['n']}" if x else f"d{d}: -" for d, x in zip(DELAYS, r)))
