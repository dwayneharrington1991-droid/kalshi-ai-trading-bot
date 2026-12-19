"""Collective Bitcoin market-pressure features from venue trades (command 90221). FEATURE CONSTRUCTION ONLY.

Inputs: per venue, per second: (last_px, buy_btc, sell_btc, n_trades). No discovery, fitting, selection or prediction
happens here. Order-book imbalance is NOT computed: the venue captures hold trades, not depth.
Outputs per second, across all venues present:
- net_flow: (buy - sell) / (buy + sell) pooled over venues (executed pressure, -1..1).
- cvd: cumulative sum of pooled (buy - sell).
- agreement: fraction of venues whose 1-s return has the same sign as the pooled return (only venues with a return).
- dispersion_bps: spread of venue last prices in basis points (cross-exchange price discovery friction).
- mean_return_bps and realised_vol_bps over a trailing window.
"""
from __future__ import annotations

import math


def build(venues: dict, t0: int, t1: int, vol_window: int = 30) -> list:
    rows = []
    cvd = 0.0
    prev_px = {}
    rets_hist = []
    for t in range(t0, t1 + 1):
        buy = sell = 0.0
        pxs = []
        rets = {}
        for v, series in venues.items():
            s = series.get(t)
            if s is None:
                continue
            px, b, sl, n = s
            buy += b
            sell += sl
            if px and px > 0:
                pxs.append(px)
                if v in prev_px and prev_px[v] > 0:
                    rets[v] = math.log(px / prev_px[v])
                prev_px[v] = px
        tot = buy + sell
        net = (buy - sell) / tot if tot > 0 else None
        cvd += (buy - sell)
        pooled = None
        if rets:
            pooled = sum(rets.values()) / len(rets)
        agree = None
        if rets and pooled is not None and pooled != 0:
            agree = sum(1 for r in rets.values() if (r > 0) == (pooled > 0) and r != 0) / len(rets)
        disp = None
        if len(pxs) >= 2:
            disp = (max(pxs) - min(pxs)) / min(pxs) * 1e4
        rets_hist.append(pooled)
        window = [r for r in rets_hist[-vol_window:] if r is not None]
        vol = None
        if len(window) >= 5:
            m = sum(window) / len(window)
            vol = math.sqrt(sum((r - m) ** 2 for r in window) / (len(window) - 1)) * 1e4
        rows.append({"t": t, "net_flow": net, "cvd": cvd, "agreement": agree, "dispersion_bps": disp,
                     "mean_return_bps": None if pooled is None else pooled * 1e4, "realised_vol_bps": vol,
                     "venues_present": len(pxs)})
    return rows
