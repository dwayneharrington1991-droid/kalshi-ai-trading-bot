"""Engine D v2: several time-series foundation models (Chronos-Bolt tiny/small, Chronos-2, TiRex, TimesFM 2.5),
zero-shot on CPU, evaluated two ways on Kalshi 15-minute BTC contracts (train Dec 1 -> validate Dec 2):

  1. standalone: sign of the forecast toward each contract, top ~40% |forecast| (threshold set on train);
  2. incremental: logistic model BASE (Kalshi momentum) and BASE+TOX+CHART2, with and without the model's
     features, same research_xex evaluation (accuracy, Brier, net after fees, market-clustered CI).

Why v2 (v1 = Chronos-Bolt tiny on BTC only, no skill): BTC 5-minute direction from its own price path is close to a
random walk, so a pure price forecaster is expected to fail there. v2 also forecasts the KALSHI contract mid path
itself (its own dynamics: drift toward settlement, mean reversion) and uses the forecast UNCERTAINTY (q90-q10 width)
as a volatility input. All inputs observed <= decision time.

Stages (resumable; one model per process to bound memory):
  --model NAME   compute forecasts for all decision keys, cached to <cache>/<NAME>.npz (skips if present)
  --evaluate     evaluate every cached model
"""
import argparse
import json
import random
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_xex as rx  # noqa: E402
from research_scalp3_tpx import markets  # noqa: E402

BAR, BTC_CTX, HOR = 5.0, 512, 60
VAL_END = "2026-12-02T03:30:00+00:00"
HS = (120, 180, 240, 300)


def btc_context(mid, T):
    vals = [mid.at(T - (k - 1) * BAR, max_age=3.0) for k in range(BTC_CTX, 0, -1)]
    arr = np.array([np.nan if v is None else v for v in vals], float)
    if np.isnan(arr).mean() > 0.1 or np.isnan(arr[-1]):
        return None
    for i in range(1, len(arr)):
        if np.isnan(arr[i]):
            arr[i] = arr[i - 1]
    arr[:np.flatnonzero(~np.isnan(arr))[0]] = arr[np.flatnonzero(~np.isnan(arr))[0]]
    return arr


def kalshi_context(rows, times, d):
    """UP contract mid on a 5 s grid from the open to d (fresh rows only, carried forward)."""
    vals, last = [], None
    for k in range(int(d // BAR) + 1):
        i = rx.sc.last_at_or_before(times, k * BAR)
        if i >= 0 and rows[i].get("ub") is not None and rows[i].get("ua") is not None:
            last = (rows[i]["ub"] + rows[i]["ua"]) / 2
        vals.append(last)
    arr = [v for v in vals if v is not None]
    return np.array(arr, float) if len(arr) >= 12 and vals[-1] is not None else None


def keys_and_contexts(a, books):
    mid = books[("coinbase", "mid")]
    keys, bctx, kctx = [], [], []
    for m in markets(a.kalshi, "2026-12-01T00:00:00+00:00", None):
        rows = m["rows"]
        if len(rows) < 100:
            continue
        times = [r["t"] for r in rows]
        opens = rx.sc.epoch(m["opens_at"])
        d = 60.0
        while d + min(HS) < 899:
            b, k = btc_context(mid, opens + d), kalshi_context(rows, times, d)
            if b is not None and k is not None:
                keys.append((m["ticker"], m["opens_at"], d))
                bctx.append(b)
                kctx.append(k)
            d += 30.0
    return keys, bctx, kctx


def select(keys, split, n_train):
    tr = [i for i, k in enumerate(keys) if k[1] < split]
    va = [i for i, k in enumerate(keys) if split <= k[1] < VAL_END]      # protected windows never forecast
    random.Random(1).shuffle(tr)
    return sorted(tr[:n_train]) + va


def run_model(a, books):
    import tsfm_adapters as ta
    out = Path(a.cache) / f"{a.model}.npz"
    if out.exists():
        print("cached", out)
        return
    keys, bctx, kctx = keys_and_contexts(a, books)
    idx = select(keys, a.split, a.train_sample)
    t0 = time.time()
    fb = ta.forecast(a.model, [bctx[i] for i in idx], HOR)
    fk = ta.forecast(a.model, [kctx[i] for i in idx], HOR)
    np.savez_compressed(out, keys=np.array([json.dumps(keys[i]) for i in idx]),
                        btc_last=np.array([bctx[i][-1] for i in idx]), kal_last=np.array([kctx[i][-1] for i in idx]),
                        fb=fb.astype(np.float32), fk=fk.astype(np.float32), seconds=time.time() - t0)
    print(a.model, "forecasts", len(idx), "seconds", round(time.time() - t0, 1))


def model_features(z, name):
    feats = {}
    for j, kj in enumerate(z["keys"]):
        k = tuple(json.loads(str(kj)))
        bl, kl = float(z["btc_last"][j]), float(z["kal_last"][j])
        f = {}
        for h in HS:
            st = h // int(BAR) - 1
            f[f"d_{name}_btc_{h}"] = float(z["fb"][j, st, 1] / bl - 1) * 1e4
            f[f"d_{name}_kal_{h}"] = float(z["fk"][j, st, 1] - kl) * 100
        f[f"d_{name}_wid"] = float((z["fb"][j, -1, 2] - z["fb"][j, -1, 0]) / bl) * 1e4
        feats[k] = f
    return feats


def evaluate_all(a, books, cross):
    ss = rx.build(a.kalshi, books, cross)
    names = sorted(p.stem for p in Path(a.cache).glob("*.npz"))
    rep = {"study": "Engine D v2 (research): zero-shot TSFMs, standalone and incremental", "models": {}}
    for name in names:
        z = np.load(Path(a.cache) / f"{name}.npz")
        mf = model_features(z, name)
        sub = []
        for s in ss:
            k = (s["ticker"], s["opens"], s["d"])
            if k not in mf:
                continue
            sg = 1 if s["side"] == "UP" else -1
            f = dict(s["f"])
            for key, v in mf[k].items():
                f[key] = v if key.endswith("_wid") else sg * v
            sub.append(dict(s, f=f))
        tr = [s for s in sub if s["opens"] < a.split]
        va = [s for s in sub if a.split <= s["opens"] < a.val_end]      # protected windows excluded
        res = {"seconds_compute": float(z["seconds"]), "train": len(tr), "val": len(va)}
        for h in HS:
            r = {}
            for src in ("btc", "kal"):
                col = f"d_{name}_{src}_{h}"
                thr = float(np.quantile([abs(s["f"][col]) for s in tr], 0.6)) if tr else 0
                c = w = 0
                for s in va:
                    lab, x = s["labels"].get(h), s["f"][col]
                    if lab is None or abs(x) < thr or x == 0:
                        continue
                    ok = ("UP" if x > 0 else "DOWN") == lab
                    c += ok
                    w += not ok
                r[f"standalone_{src}"] = {"accuracy": round(c / (c + w), 3) if c + w else None, "calls": c + w}
            mcols = [f"d_{name}_btc_{h}", f"d_{name}_kal_{h}", f"d_{name}_wid"]
            for base_name, base in (("BASE", rx.GROUPS["BASE"]),
                                    ("BASE+TOX+CHART2", rx.GROUPS["BASE"] + rx.GROUPS["TOXICITY"] + rx.GROUPS["CHART2"])):
                for lab, cols in ((base_name, base), (base_name + "+D", base + mcols)):
                    e = rx.evaluate(tr, va, cols, h)
                    if e:
                        r[lab] = {k: e[k] for k in ("accuracy", "coverage", "brier", "calls",
                                                    "buy_calls_net_per_signal_by_delay",
                                                    "buy_calls_net_per_signal_ci95_markets")}
            res[str(h)] = r
        rep["models"][name] = res
    Path(a.out).write_text(json.dumps(rep, indent=1))
    for name, res in rep["models"].items():
        for h in HS:
            r = res[str(h)]
            g = lambda k: (r.get(k) or {}).get("accuracy")
            gb = lambda k: (r.get(k) or {}).get("brier")
            print(name, h, "sa_btc", g("standalone_btc"), "sa_kal", g("standalone_kal"),
                  "| BASE", g("BASE"), gb("BASE"), "+D", g("BASE+D"), gb("BASE+D"),
                  "| B+T+C", g("BASE+TOX+CHART2"), gb("BASE+TOX+CHART2"), "+D", g("BASE+TOX+CHART2+D"),
                  gb("BASE+TOX+CHART2+D"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kalshi", nargs="+", required=True)
    ap.add_argument("--books", nargs="+", required=True)
    ap.add_argument("--cross", nargs="+", required=True)
    ap.add_argument("--split", default="2026-12-02T00:00:00+00:00")
    ap.add_argument("--train-sample", type=int, default=1500)
    ap.add_argument("--val-end", default="2026-12-02T03:30:00+00:00")
    ap.add_argument("--cache", required=True)
    ap.add_argument("--model")
    ap.add_argument("--evaluate", action="store_true")
    ap.add_argument("--out", default="engine_d2.json")
    a = ap.parse_args()
    Path(a.cache).mkdir(parents=True, exist_ok=True)
    books = rx.load_books(a.books)
    if a.model:
        run_model(a, books)
    if a.evaluate:
        evaluate_all(a, books, rx.load_cross(a.cross))


if __name__ == "__main__":
    main()
