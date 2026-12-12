"""Venue-only predictive test of Bitcoin price direction (command 90225). Pre-registered in
docs/ROAD90_VENUE_PREDICTION_PREREG.md. Bitcoin only; no Kalshi data; nothing tuned on validation days.
"""
from __future__ import annotations

import csv
import io
import zipfile
from pathlib import Path

import numpy as np

HORIZONS = [5, 10, 15, 20, 30, 60, 120]
LOOKBACK = 60
SEED = 225
BLOCK_S = 60
N_BOOT = 1000
FEATURES = ["net5", "net15", "net30", "cvd30", "cvd_acc", "ret5", "ret15", "divergence", "count_z", "exh_buy", "exh_sell"]


def read_day(zip_path: Path) -> dict:
    """Trades -> per-second bars. Returns dict with arrays over the whole day (seconds from the first trade's second)."""
    z = zipfile.ZipFile(zip_path)
    t_us, px, qty, maker = [], [], [], []
    with z.open(z.namelist()[0]) as fh:
        for row in csv.reader(io.TextIOWrapper(fh, encoding="utf-8")):
            t_us.append(int(row[4])); px.append(float(row[1])); qty.append(float(row[2])); maker.append(row[5] == "True")
    t = np.asarray(t_us, dtype=np.int64) // 1_000_000
    px = np.asarray(px); qty = np.asarray(qty); sold = np.asarray(maker)
    s0, s1 = int(t.min()), int(t.max())
    idx = (t - s0).astype(np.int64)
    n = s1 - s0 + 1
    buy = np.bincount(idx, weights=np.where(sold, 0.0, qty), minlength=n)
    sell = np.bincount(idx, weights=np.where(sold, qty, 0.0), minlength=n)
    cnt = np.bincount(idx, minlength=n).astype(float)
    last = np.full(n, np.nan)
    last_px = np.full(n, np.nan)
    order = np.argsort(t_us, kind="stable")
    last_px[idx[order]] = px[order]               # last trade in each second (ordered by time)
    # causal forward fill of price
    cur = np.nan
    for i in range(n):
        if not np.isnan(last_px[i]):
            cur = last_px[i]
        last[i] = cur
    return {"start": s0, "buy": buy, "sell": sell, "count": cnt, "price": last}


def features_at(bars: dict, t: int) -> np.ndarray | None:
    """Causal features at second index t (uses bars[..t] only; needs LOOKBACK seconds of history)."""
    if t < LOOKBACK:
        return None
    b, s, c, p = bars["buy"], bars["sell"], bars["count"], bars["price"]
    net = b - s
    def netw(k):
        return net[t - k + 1: t + 1].sum()
    cvd_now = net[t - 29: t + 1].sum()
    cvd_prev = net[t - 59: t - 29].sum()
    ret5 = p[t] - p[t - 5]
    ret15 = p[t] - p[t - 15]
    divergence = 1.0 if (ret15 > 0) != (netw(15) > 0) else 0.0
    window = c[t - 59: t + 1]
    mu, sd = window.mean(), window.std(ddof=1) if window.std(ddof=1) > 0 else 1.0
    count_z = (c[t] - mu) / sd
    recent = net[t - 29: t + 1]
    exh_buy = float(recent.max())
    exh_sell = float(recent.min())
    return np.array([netw(5), netw(15), netw(30), cvd_now, cvd_now - cvd_prev, ret5, ret15, divergence,
                     count_z, exh_buy, exh_sell], dtype=float)


def dataset(bars: dict, horizon: int):
    """Rows: features at t, target sign of price(t+H)-price(t), and the decision second t. Excludes zero moves and
    the last 120 s of the day so no outcome crosses the day boundary."""
    p = bars["price"]
    n = len(p)
    X, y, T = [], [], []
    for t in range(LOOKBACK, n - max(HORIZONS)):
        f = features_at(bars, t)
        if f is None or np.isnan(p[t + horizon]) or np.isnan(p[t]) or p[t + horizon] == p[t]:
            continue
        X.append(f); y.append(1 if p[t + horizon] > p[t] else 0); T.append(t)
    return np.array(X), np.array(y), np.array(T)


def momentum_sign(bars: dict, T: np.ndarray) -> np.ndarray:
    p = bars["price"]
    return np.array([1 if p[t] > p[t - 15] else 0 for t in T])


def block_bootstrap_diff(cand_ok: np.ndarray, base_ok: np.ndarray, T: np.ndarray) -> tuple:
    rng = np.random.default_rng(SEED)
    d = cand_ok.astype(float) - base_ok.astype(float)
    blocks = T // BLOCK_S
    uniq = np.unique(blocks)
    groups = [np.where(blocks == u)[0] for u in uniq]
    stats = []
    for _ in range(N_BOOT):
        pick = rng.integers(0, len(groups), len(groups))
        idx = np.concatenate([groups[i] for i in pick])
        stats.append(d[idx].mean())
    lo, hi = np.percentile(stats, [2.5, 97.5])
    return float(d.mean()), float(lo), float(hi)
