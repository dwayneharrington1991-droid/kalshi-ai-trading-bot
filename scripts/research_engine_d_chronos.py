"""Engine D: zero-shot Chronos-Bolt (amazon/chronos-bolt-tiny, CPU) forecasts of BTC 2-5 min ahead, tested as a
predictor of Kalshi contract-bid direction against simple baselines. Research only (local research venv; nothing
is installed on the server).

Context: Coinbase mid on a 5 s grid (last value observed at or before each grid time, <= 3 s old), 512 bars
(~42 min) ending at the decision time. Forecast: 60 bars (300 s); median quantile. A contract call is the sign of
the forecast BTC return toward that contract (UP follows BTC, DOWN opposite) when |forecast| >= a threshold set on a
bounded sample of Dec 1 decisions for ~40% coverage. Evaluated on Dec 2 decisions with the research_xex labels.
"""
import argparse
import bisect
import json
import math
import random
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_xex as rx  # noqa: E402

BAR, CTX, HOR = 5.0, 512, 60
STEPS = {120: 24, 180: 36, 240: 48, 300: 60}


def context(mid, T):
    vals = []
    for k in range(CTX, 0, -1):
        v = mid.at(T - (k - 1) * BAR, max_age=3.0)
        vals.append(np.nan if v is None else v)
    arr = np.array(vals, dtype=float)
    if np.isnan(arr).mean() > 0.1 or np.isnan(arr[-1]):
        return None
    for i in range(1, len(arr)):            # causal fill: carry the last observed price forward
        if np.isnan(arr[i]):
            arr[i] = arr[i - 1]
    first = np.flatnonzero(~np.isnan(arr))[0]
    arr[:first] = arr[first]
    return arr


def forecast(pipe, ctxs):
    import torch
    out = []
    for i in range(0, len(ctxs), 64):
        batch = torch.tensor(np.stack(ctxs[i:i + 64]), dtype=torch.float32)
        q, _ = pipe.predict_quantiles(batch, prediction_length=HOR, quantile_levels=[0.5])
        out.extend(q[:, :, 0].numpy())
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kalshi", nargs="+", required=True)
    ap.add_argument("--books", nargs="+", required=True)
    ap.add_argument("--cross", nargs="+", required=True)
    ap.add_argument("--split", default="2026-12-02T00:00:00+00:00")
    ap.add_argument("--train-sample", type=int, default=800)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    from chronos import BaseChronosPipeline
    pipe = BaseChronosPipeline.from_pretrained("amazon/chronos-bolt-tiny", device_map="cpu")
    books, cross = rx.load_books(a.books), rx.load_cross(a.cross)
    ss = rx.build(a.kalshi, books, cross)
    mid = books[("coinbase", "mid")]
    # one forecast per (market, decision time): both contracts share it
    keys = sorted({(s["ticker"], s["opens"], s["d"]) for s in ss})
    T_of = lambda k: rx.sc.epoch(k[1]) + k[2]
    train_keys = [k for k in keys if k[1] < a.split]
    val_keys = [k for k in keys if k[1] >= a.split]
    random.Random(1).shuffle(train_keys)
    use = train_keys[:a.train_sample] + val_keys
    ctxs, ok_keys = [], []
    for k in use:
        c = context(mid, T_of(k))
        if c is not None:
            ctxs.append(c)
            ok_keys.append(k)
    fc = dict(zip(ok_keys, forecast(pipe, ctxs)))
    last = {k: c[-1] for k, c in zip(ok_keys, ctxs)}
    pred = {k: {h: float(fc[k][st - 1] / last[k] - 1) for h, st in STEPS.items()} for k in fc}
    rep = {"study": "Engine D zero-shot Chronos-Bolt tiny vs baselines (research)", "forecasts": len(fc),
           "train_sample_forecasts": sum(1 for k in fc if k[1] < a.split), "results": {}}
    for h in STEPS:
        tr = [abs(pred[k][h]) for k in fc if k[1] < a.split]
        thr = float(np.quantile(tr, 0.6)) if tr else 0.0
        res = {"threshold_abs_return": thr}
        for name in ("CHRONOS", "MOM120_12c", "BTC30_sign"):
            c = w = n = 0
            btc_c = btc_n = 0
            for s in ss:
                k = (s["ticker"], s["opens"], s["d"])
                if s["opens"] < a.split or k not in pred:
                    continue
                lab = s["labels"].get(h)
                if lab is None:
                    continue
                n += 1
                sg = 1 if s["side"] == "UP" else -1
                if name == "CHRONOS":
                    r = pred[k][h]
                    call = None if abs(r) < thr else ("UP" if r * sg > 0 else "DOWN")
                    if s["side"] == "UP" and abs(r) >= thr:      # BTC-direction check once per decision
                        T = T_of(k)
                        now, fut = mid.at(T), mid.at(T + h, 3.0)
                        if now and fut and fut != now:
                            btc_n += 1
                            btc_c += (fut > now) == (r > 0)
                elif name == "MOM120_12c":
                    x = s["f"].get("k_mom120")
                    call = None if x is None or abs(x) < 12 else ("UP" if x > 0 else "DOWN")
                else:
                    x = s["f"].get("cb_r30")
                    call = None if x is None or x == 0 else ("UP" if x > 0 else "DOWN")
                if call is None:
                    continue
                ok = call == lab
                c += ok
                w += not ok
            res[name] = {"calls": c + w, "accuracy": round(c / (c + w), 3) if c + w else None,
                         "coverage": round((c + w) / n, 3) if n else None}
            if name == "CHRONOS":
                res[name]["btc_direction_accuracy"] = round(btc_c / btc_n, 3) if btc_n else None
                res[name]["btc_direction_n"] = btc_n
        rep["results"][str(h)] = res
    Path(a.out).write_text(json.dumps(rep, indent=1))
    print(json.dumps(rep["results"], indent=0))


if __name__ == "__main__":
    main()
