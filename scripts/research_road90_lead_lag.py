"""Lead-lag: external BTC price moves vs Kalshi YES-mid repricing, aligned on RECEIPT time (research only).

External: handoff cross.csv.gz (BTC-USD, Coinbase-style product naming; the venue is NOT labelled in the file, so the
attribution is an assumption). Value used at time t = last external mid whose received_ts <= t (causal); stale if older
than EXT_MAX_AGE_S. Kalshi: YES mid from the dev bundle; value used = last mid with receipt time <= t; stale if older
than KAL_MAX_AGE_S. Grid: every GRID_S seconds over each market's own span. Returns are GRID_S-second changes.
Lag L (seconds): correlation of external return at grid i with Kalshi return at grid i+L/GRID_S, pooled over markets.
Positive L means Kalshi repricing comes AFTER the external move (external leads).
A shuffle control breaks cross-market timing (shuffles external returns within each market) to show the chance level.
DEVELOPMENT ONLY. Exchange-to-receipt delay is reported from event_ts vs received_ts.
"""
from __future__ import annotations

import bisect
import csv
import gzip
import random
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_sell_timing as ST  # noqa: E402

CROSS = Path(__file__).resolve().parents[2] / "handoff" / "dev_bundle_20261205" / "cross.csv.gz"
EXT_MAX_AGE_S = 10.0
KAL_MAX_AGE_S = 30.0
GRID_S = 5
LAGS_S = [-30, -20, -15, -10, -5, 0, 5, 10, 15, 20, 30, 45, 60]


def load_external(path: Path):
    times, mids, delays = [], [], []
    product_ok = 0
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if row["product"] != "BTC-USD":
                continue
            bid, ask = float(row["bid"]), float(row["ask"])
            rt = float(row["received_ts"])
            times.append(rt)
            mids.append((bid + ask) / 2)
            delays.append(rt - float(row["event_ts"]))
            product_ok += 1
    order = sorted(range(len(times)), key=lambda i: times[i])
    return [times[i] for i in order], [mids[i] for i in order], delays, product_ok


def last_known(times, values, t):
    i = bisect.bisect_right(times, t) - 1
    return None if i < 0 else (t - times[i], values[i])


def market_grid(markets, ext_t, ext_m):
    per_market = []
    for tk, pts in markets:
        if len(pts) < 2:
            continue
        kt = [p[0] for p in pts]
        km = [(p[1] + p[2]) / 2 for p in pts]
        t0, t1 = kt[0], kt[-1]
        xs, ks = [], []
        t = t0
        while t <= t1:
            ex = last_known(ext_t, ext_m, t)
            kl = last_known(kt, km, t)
            if ex and kl and ex[0] <= EXT_MAX_AGE_S and kl[0] <= KAL_MAX_AGE_S:
                xs.append(ex[1]); ks.append(kl[1])
            else:
                xs.append(None); ks.append(None)
            t += GRID_S
        per_market.append((tk, xs, ks))
    return per_market


def pearson(a, b):
    n = len(a)
    if n < 10:
        return None
    ma, mb = sum(a) / n, sum(b) / n
    va = sum((x - ma) ** 2 for x in a); vb = sum((y - mb) ** 2 for y in b)
    if va <= 0 or vb <= 0:
        return None
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (va * vb) ** 0.5


def lag_corr(per_market, lag_s, shuffle=None):
    k = lag_s // GRID_S
    xs_all, ks_all = [], []
    rng = random.Random(shuffle) if shuffle is not None else None
    for _, xs, ks in per_market:
        rx = [None if (xs[i] is None or xs[i - 1] is None) else xs[i] - xs[i - 1] for i in range(1, len(xs))]
        rk = [None if (ks[i] is None or ks[i - 1] is None) else ks[i] - ks[i - 1] for i in range(1, len(ks))]
        if rng is not None:
            valid = [v for v in rx if v is not None]
            rng.shuffle(valid)
            it = iter(valid)
            rx = [None if v is None else next(it) for v in rx]
        for i in range(len(rx)):
            j = i + k
            if 0 <= j < len(rk) and rx[i] is not None and rk[j] is not None:
                xs_all.append(rx[i]); ks_all.append(rk[j])
    return pearson(xs_all, ks_all), len(xs_all)


def run():
    ext_t, ext_m, delays, n_ext = load_external(CROSS)
    markets = list(ST.market_series(ST.BUNDLE))
    pm = market_grid(markets, ext_t, ext_m)
    rows = []
    for L in LAGS_S:
        r, n = lag_corr(pm, L)
        r_sh, _ = lag_corr(pm, L, shuffle=7)
        rows.append({"lag_s": L, "corr": None if r is None else round(r, 4), "n": n,
                     "shuffle_control": None if r_sh is None else round(r_sh, 4)})
    delays_sorted = sorted(d for d in delays if d >= 0)
    return {"status": "development_only", "external_rows_btc": n_ext, "markets_used": sum(1 for _, xs, _ in pm if any(x is not None for x in xs)),
            "external_delay_s": {"median": round(st.median(delays_sorted), 4),
                                 "p95": round(delays_sorted[int(len(delays_sorted) * 0.95)], 4)} if delays_sorted else None,
            "grid_s": GRID_S, "ext_max_age_s": EXT_MAX_AGE_S, "kal_max_age_s": KAL_MAX_AGE_S, "lags": rows,
            "venue_assumption": "external venue NOT labelled in the file; Coinbase-style product naming only"}


if __name__ == "__main__":
    import json
    print(json.dumps(run(), indent=1))
