"""ROAD TO 90 development: incremental value of causal executed-flow features (fit window, development only).

Same opportunities, labels and protocol as research_road90_supervised.py, for entry band 36-45 cents,
targets +20/+25/+30/+35/+40 and horizons 180-300 s. Two feature sets are compared:
  base  : quote / momentum / time / microstructure features already used
  flow  : base + Coinbase executed-flow features over trailing 60 s and 180 s windows
          (buy-sell imbalance, buy/sell volume, CVD change). Strictly causal: only trades with timestamp <= decision time.
Reported: test AUC (base vs flow), OOF AUC on train, selected trades and net for each set.
The 34 test markets have been examined before; this is development evidence only.
"""
import gzip
import csv
import json
import math
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_road90_dev_bid as dev  # noqa: E402
import research_road90_targets as tg  # noqa: E402
import research_road90_supervised as sup  # noqa: E402

BAND = (0.36, 0.45)
TARGETS = [0.20, 0.25, 0.30, 0.35, 0.40]
HORIZONS = [180, 210, 240, 270, 300]
WINDOWS = [60, 180]


def load_flow(path, venue="coinbase"):
    ts, buy, sell, cvd = [], [], [], []
    with gzip.open(path, "rt", encoding="utf-8") as f:
        r = csv.DictReader(f)
        for row in r:
            if row["venue"] != venue:
                continue
            ts.append(int(float(row["ts"])))
            buy.append(float(row["buy_btc"])); sell.append(float(row["sell_btc"]))
            cvd.append(float(row["cvd_btc"]))
    order = np.argsort(ts)
    ts = np.array(ts, dtype=np.int64)[order]
    buy = np.array(buy)[order]; sell = np.array(sell)[order]; cvd = np.array(cvd)[order]
    cb = np.concatenate([[0.0], np.cumsum(buy)]); cs = np.concatenate([[0.0], np.cumsum(sell)])
    return ts, cb, cs, cvd


def flow_features(markets, meta, flow_path):
    ts, cb, cs, cvd = load_flow(flow_path)
    # sorted cumulative lookup: sum of buy/sell with ts in (a, b]
    def window_sum(cum, a, b):
        ia = np.searchsorted(ts, a, side="right"); ib = np.searchsorted(ts, b, side="right")
        return cum[ib] - cum[ia]

    def cvd_at(t):
        i = np.searchsorted(ts, t, side="right") - 1
        return cvd[i] if i >= 0 else 0.0

    opens = {}
    for m in markets:
        opens[m["ticker"]] = datetime.fromisoformat(m["opens"].replace("Z", "+00:00")).timestamp()
    feats = []
    for mk_no, ticker, side, t in meta:
        base_t = opens[ticker] + float(t)
        row = []
        for w in WINDOWS:
            b = window_sum(cb, base_t - w, base_t); s = window_sum(cs, base_t - w, base_t)
            imb = (b - s) / (b + s + 1e-9)
            dcvd = cvd_at(base_t) - cvd_at(base_t - w)
            row += [imb, math.log1p(b), math.log1p(s), dcvd]
        feats.append(row)
    return np.array(feats, float)


def run(markets, n_train, h, Xb, meta, ea, xb, mx, mk, F):
    out = []
    for d in TARGETS:
        for name, X in [("base", Xb), ("flow", np.hstack([Xb, F]))]:
            r = sup.run_cell(X, mk, ea, xb, mx, n_train, "36-45", d, h)
            out.append({"feature_set": name, **r})
    return out


def main():
    src, flow_path, outp = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    markets = dev.load(src); n_train = int(math.floor(len(markets) * dev.TRAIN_FRAC))
    res = {"schema": "road90-flow-lift.v1", "status": "DEVELOPMENT_ONLY_NOT_INDEPENDENT",
           "split": {"train_markets": n_train, "test_markets": len(markets) - n_train}, "cells": []}
    for h in HORIZONS:
        Xb, meta, ea, xb, mx, tt = tg.build_extended(markets, h)
        mk = meta[:, 0].astype(int)
        F = flow_features(markets, meta, flow_path)
        cells = run(markets, n_train, h, Xb, meta, ea, xb, mx, mk, F)
        for c in cells:
            c["horizon_s"] = h
        res["cells"].extend(cells)
        print(h, "done", flush=True)
    outp.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print("wrote", outp)


if __name__ == "__main__":
    main()
