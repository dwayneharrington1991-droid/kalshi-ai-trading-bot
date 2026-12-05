"""Kalshi ask-queue depletion entry test (dev bundle only). Signal: same ask price for the last W s while the
displayed ask size fell by >= D% (buyers eating the queue before the price steps up). Entry at the executable ask
after a reaction delay (owner band 20-70c), exit first fresh bid reaching +obj net within H s, else last bid.
Chronological 70/30 split: dev picks D, check scored once."""
import bisect, gzip, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import research_scalp as sc
B = sys.argv[1]
W, DELAY, H, OBJ = 10, 5, 120, 0.05
mk = sorted((json.loads(l) for l in gzip.open(os.path.join(B, "kalshi.jsonl.gz"), "rt")), key=lambda m: m["opens_at"])
cut = int(len(mk) * 0.7)
def events(markets):
    out = []
    for m in markets:
        ci = {c: i for i, c in enumerate(m["cols"])}
        rows = [r for r in m["rows"] if r[ci["quote_age"]] is not None and r[ci["quote_age"]] <= 10]
        ts = [r[ci["t"]] for r in rows]
        last = {"UP": -1e9, "DOWN": -1e9}
        for k, r in enumerate(rows):
            t = r[ci["t"]]
            if t < 30 or t > 900 - H - 20: continue
            p = bisect.bisect_left(ts, t - W)
            if p >= k or t - ts[p] > W + 3: continue
            for side, (ak, asz, bk, bsz) in sc.SIDES.items():
                if t - last[side] < 15: continue
                a0, s0, a1, s1 = rows[p][ci[ak]], rows[p][ci[asz]], r[ci[ak]], r[ci[asz]]
                if None in (a0, s0, a1, s1) or a0 != a1 or s0 <= 0: continue
                dep = 1 - s1 / s0
                if dep <= 0: continue
                j = bisect.bisect_left(ts, t + DELAY)
                if j >= len(rows) or ts[j] > t + DELAY + 5: continue
                e = rows[j][ci[ak]]
                if e is None or (rows[j][ci[asz]] or 0) < 1 or not 0.20 <= e <= 0.70: continue
                path = [rows[q][ci[bk]] for q in range(j + 1, len(rows)) if ts[q] <= ts[j] + H and rows[q][ci[bk]] is not None and (rows[q][ci[bsz]] or 0) >= 1]
                if not path: continue
                hit = next((x for x in path if sc.exit_net(x, e, 1.0) >= OBJ), None)
                out.append((dep, m["ticker"], sc.exit_net(hit if hit is not None else path[-1], e, 1.0), hit is not None, e > a1 + 1e-9))
                last[side] = t
    return out
def s(v):
    if not v: return {"n": 0}
    n = [x[2] for x in v]
    return {"n": len(v), "markets": len({x[1] for x in v}), "net_c": round(100 * sum(n) / len(n), 2),
            "profitable_pct": round(100 * sum(x > 0 for x in n) / len(n), 1), "hit_pct": round(100 * sum(x[3] for x in v) / len(v), 1),
            "ask_stepped_up_before_entry_pct": round(100 * sum(x[4] for x in v) / len(v), 1)}
dev, chk = events(mk[:cut]), events(mk[cut:])
res = {f"dev_dep>={d}": s([x for x in dev if x[0] >= d]) for d in (0.0, 0.3, 0.5, 0.7, 0.9)}
best = max((d for d in (0.3, 0.5, 0.7, 0.9) if res[f"dev_dep>={d}"].get("n", 0) >= 30), key=lambda d: res[f"dev_dep>={d}"]["net_c"], default=None)
res["chosen"] = best
res["check_all_depleting"] = s([x for x in chk if x[0] > 0])
if best is not None:
    res[f"check_dep>={best}"] = s([x for x in chk if x[0] >= best])
print(json.dumps({"W_s": W, "delay_s": DELAY, "H_s": H, "obj_net": OBJ, **res}, indent=1))
