"""Anticipatory lead-lag entry test (dev bundle only): does a sharp Coinbase move in the last L seconds, before the
Kalshi contract has repriced, make buying that contract (executable ask after a reaction delay, owner's 20-70c band)
profitable after fees? Exit: first fresh bid reaching +obj net within H s, else last fresh bid at H.
Chronological split: first 70% of markets = dev (choose threshold), last 30% = check (scored once)."""
import bisect, csv, gzip, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import research_scalp as sc
B = sys.argv[1]
cb_t, cb_p = [], []
for r in csv.DictReader(gzip.open(os.path.join(B, "books.csv.gz"), "rt")):
    if r["venue"] == "coinbase" and r["status"] == "LIVE" and r["mid"]:
        cb_t.append(float(r["ts"])); cb_p.append(float(r["mid"]))
def px(t):
    k = bisect.bisect_right(cb_t, t) - 1
    return cb_p[k] if k >= 0 and t - cb_t[k] <= 2 else None
from datetime import datetime
mk = [json.loads(l) for l in gzip.open(os.path.join(B, "kalshi.jsonl.gz"), "rt")]
mk.sort(key=lambda m: m["opens_at"])
cut = int(len(mk) * 0.7)
L, DELAY, H, OBJ = 10, 5, 120, 0.05
def events(markets):
    out = []
    for m in markets:
        o = datetime.fromisoformat(m["opens_at"]).timestamp(); ci = {c: i for i, c in enumerate(m["cols"])}
        rows = [r for r in m["rows"] if r[ci["quote_age"]] is not None and r[ci["quote_age"]] <= 10]
        ts = [r[ci["t"]] for r in rows]; last = -1e9
        for k, r in enumerate(rows):
            t = r[ci["t"]]
            if t < 30 or t > 900 - H - 20 or t - last < 15: continue
            a, b = px(o + t - L), px(o + t)
            if a is None or b is None: continue
            ret = (b - a) / a * 1e4                      # bp over L s
            side = "UP" if ret > 0 else "DOWN"
            ak, asz, bk, bsz = sc.SIDES[side]
            j = bisect.bisect_left(ts, t + DELAY)
            if j >= len(rows) or ts[j] > t + DELAY + 5: continue
            e = rows[j][ci[ak]]
            if e is None or (rows[j][ci[asz]] or 0) < 1 or not 0.20 <= e <= 0.70: continue
            path = [rows[q][ci[bk]] for q in range(j + 1, len(rows)) if ts[q] <= ts[j] + H and rows[q][ci[bk]] is not None and (rows[q][ci[bsz]] or 0) >= 1]
            if not path: continue
            hit = next((x for x in path if sc.exit_net(x, e, 1.0) >= OBJ), None)
            out.append((abs(ret), m["ticker"], sc.exit_net(hit if hit is not None else path[-1], e, 1.0), hit is not None))
            last = t
    return out
dev, chk = events(mk[:cut]), events(mk[cut:])
def s(v):
    if not v: return {"n": 0}
    n = [x[2] for x in v]
    return {"n": len(v), "markets": len({x[1] for x in v}), "net_c": round(100 * sum(n) / len(n), 2),
            "profitable_pct": round(100 * sum(x > 0 for x in n) / len(n), 1), "hit_pct": round(100 * sum(x[3] for x in v) / len(v), 1)}
res = {"dev_all": s(dev)}
for thr in (1, 2, 3, 5, 8):
    res[f"dev_|ret|>={thr}bp"] = s([x for x in dev if x[0] >= thr])
best = max((thr for thr in (1, 2, 3, 5, 8) if res[f"dev_|ret|>={thr}bp"].get("n", 0) >= 30),
           key=lambda thr: res[f"dev_|ret|>={thr}bp"]["net_c"], default=None)
res["chosen_threshold_bp"] = best
res["check_all"] = s(chk)
if best is not None:
    res[f"check_|ret|>={best}bp"] = s([x for x in chk if x[0] >= best])
print(json.dumps({"L_s": L, "delay_s": DELAY, "H_s": H, "obj_net": OBJ, "dev_markets": cut, "check_markets": len(mk) - cut, **res}, indent=1))
