"""Engine G: calibration of the live SHADOW opportunity scanners from the append-only scalp ledger (read-only).

For each scanner book: each signal's p (model probability that the executable bid rises within 300 s) is paired with
its horizon exit. Outcome "bid rose" = horizon exit bid > the bid implied at entry is not stored, so the proxy is
"net after both fees > 0" (what a manual buyer cares about) plus the raw exit-minus-entry. Reports reliability by p
bin, Brier against the proxy, and net per signal by bin with a market-clustered bootstrap CI.
"""
import argparse
import json
import random
import sqlite3
from pathlib import Path

BOOKS = {"XEX_TOX_SHADOW": ("SHADOW_TOX_SIGNAL", "SHADOW_TOX_EXIT"),
         "XEX_CHART2_SHADOW": ("SHADOW_CHART2_SIGNAL", "SHADOW_CHART2_EXIT")}
BINS = (0.0, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8, 1.01)


def ci(per_market, B=2000, seed=7):
    keys = list(per_market)
    if len(keys) < 5:
        return None
    rnd, vals = random.Random(seed), []
    for _ in range(B):
        s = n = 0.0
        for _k in keys:
            a, c = per_market[keys[rnd.randrange(len(keys))]]
            s += a
            n += c
        vals.append(s / n if n else 0.0)
    vals.sort()
    return [round(vals[int(.025 * B)], 4), round(vals[int(.975 * B) - 1], 4)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ledger", default=str(Path.home() / "dual-ai-alerts" / "scalp" / "scalp.sqlite3"))
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    db = sqlite3.connect(f"file:{a.ledger}?mode=ro", uri=True, timeout=5)
    rep = {"study": "Engine G scanner calibration (shadow ledgers; research)", "books": {}}
    for book, (ks, ke) in BOOKS.items():
        sig = {i: (json.loads(d or "{}").get("p_rise"), px, tk) for i, px, tk, d in db.execute(
            "SELECT id, price, ticker, detail FROM events WHERE book=? AND kind=?", (book, ks))}
        rows = []
        for px, net, d in db.execute("SELECT price, net, detail FROM events WHERE book=? AND kind=?", (book, ke)):
            sid = json.loads(d or "{}").get("signal_id")
            if sid in sig and net is not None and sig[sid][0] is not None:
                rows.append({"p": sig[sid][0], "entry": sig[sid][1], "exit": px, "net": net, "ticker": sig[sid][2]})
        res = {"scored": len(rows)}
        if rows:
            res["brier_vs_profitable"] = round(sum((r["p"] - (r["net"] > 0)) ** 2 for r in rows) / len(rows), 4)
            pm = {}
            for r in rows:
                x = pm.setdefault(r["ticker"], [0.0, 0])
                x[0] += r["net"]
                x[1] += 1
            res["net_per_signal"] = round(sum(r["net"] for r in rows) / len(rows), 4)
            res["net_ci95_markets"] = ci(pm)
            res["bins"] = []
            for lo, hi in zip(BINS, BINS[1:]):
                b = [r for r in rows if lo <= r["p"] < hi]
                if not b:
                    continue
                res["bins"].append({"p": f"[{lo},{hi})", "n": len(b), "mean_p": round(sum(r["p"] for r in b) / len(b), 3),
                                    "profitable_share": round(sum(r["net"] > 0 for r in b) / len(b), 3),
                                    "exit_above_entry_share": round(sum(r["exit"] > r["entry"] for r in b) / len(b), 3),
                                    "net_per_signal": round(sum(r["net"] for r in b) / len(b), 4)})
        rep["books"][book] = res
    Path(a.out).write_text(json.dumps(rep, indent=1))
    print(json.dumps(rep, indent=1))


if __name__ == "__main__":
    main()
