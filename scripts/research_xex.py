"""XEX: does cross-exchange / cross-crypto / order-flow / candle information improve 2-5 minute forecasts of Kalshi
executable bid direction? Research only (nothing here is imported by a live service).

Data (all genuine, timestamped, public): Kalshi top-of-book per tick (8768 journal extract), Coinbase + Kraken BTC
per-second book rows (mid, spread, depth imbalance, aggressor buy/sell volume, CVD, walls) from the read-only
orderbook collector, and Coinbase per-second prices for BTC/ETH/SOL/XRP/DOGE/BNB from the crossmarket collector.
Kalshi and exchange series are aligned on the exchange sample/receipt time at or before the decision (never after).
Missing or stale (>3 s) inputs stay missing (feature = 0 plus a missing flag); nothing is forward-filled further.

Labels mirror research_horizon_predictors (30 s grid, executable bid, 4 s tolerance, FLAT counts as wrong).
Split: chronological by market open. TRAIN = markets opening before SPLIT; VALIDATION = after. Models (logistic
regression, L2) are fitted on TRAIN only; the call threshold is set on TRAIN for ~40% coverage.
"""
import argparse
import bisect
import csv
import gzip
import json
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_scalp as sc  # noqa: E402
import research_horizon_predictors as hp  # noqa: E402
from research_scalp3_tpx import markets  # noqa: E402

HORIZONS = (120, 180, 240, 300)
STALE = 3.0


class Series:
    def __init__(self):
        self.t, self.v = [], []

    def at(self, t, max_age=STALE):
        i = bisect.bisect_right(self.t, t) - 1
        if i < 0 or t - self.t[i] > max_age:
            return None
        return self.v[i]


def load_books(paths):
    s = {}
    for p in paths:
        for r in csv.DictReader(gzip.open(p, "rt")):
            if r["status"] != "LIVE":
                continue
            ts = float(r["ts"])
            for k in ("mid", "cvd", "imb_010", "imb_025", "spread", "buy_1s", "sell_1s", "top_bid_wall", "top_ask_wall",
                      "bid_025", "ask_025"):
                try:
                    v = float(r[k])
                except (TypeError, ValueError):
                    continue
                ser = s.setdefault((r["venue"], k), Series())
                ser.t.append(ts)
                ser.v.append(v)
    return s


def load_cross(paths):
    s = {}
    for p in paths:
        for r in csv.DictReader(gzip.open(p, "rt")):
            try:
                rt, px = float(r["received_ts"]), float(r["price"])
            except (TypeError, ValueError):
                continue
            ser = s.setdefault(r["product"], Series())
            ser.t.append(rt)
            ser.v.append(px)
    for ser in s.values():
        order = np.argsort(ser.t)
        ser.t = [ser.t[i] for i in order]
        ser.v = [ser.v[i] for i in order]
    return s


def ret(ser, T, lb, log=True):
    a, b = ser.at(T) if ser else None, ser.at(T - lb) if ser else None
    if a is None or b is None or b <= 0:
        return None
    return math.log(a / b) * 1e4 if log else a - b      # basis points


def candles(ser, T, bar, n):
    """Close prices of the last n bars of `bar` seconds ending at T (genuine samples only; None if any missing)."""
    out = []
    for k in range(n, 0, -1):
        v = ser.at(T - (k - 1) * bar, max_age=bar)
        if v is None:
            return None
        out.append(v)
    return out


def rsi(cl):
    g = [max(0.0, b - a) for a, b in zip(cl, cl[1:])]
    l_ = [max(0.0, a - b) for a, b in zip(cl, cl[1:])]
    ag, al = sum(g) / len(g), sum(l_) / len(l_)
    return 50.0 if ag + al == 0 else 100 * ag / (ag + al)


def ema(cl, n):
    k, e = 2 / (n + 1), cl[0]
    for x in cl[1:]:
        e = x * k + e * (1 - k)
    return e


GROUPS = {
    "BASE": ["k_mom30", "k_mom120"],
    "COINBASE": ["cb_r5", "cb_r15", "cb_r30", "cb_r60"],
    "KRAKEN": ["kr_r5", "kr_r15", "kr_r30", "kr_r60"],
    "FLOW": ["cb_cvd30", "cb_cvd60", "kr_cvd30", "kr_cvd60", "cb_imb", "kr_imb", "cb_wall", "kr_wall"],
    "ALTS": ["eth_r30", "eth_r60", "sol_r30", "alt_r60", "btc_eth_div60"],
    "CANDLES": ["rsi15", "ema9_21_5s", "bb_z15", "macd15", "green_run5"],
    "LAG": ["kalshi_lag30"],
    "KMICRO": ["k_qimb", "k_microtilt"],
    "TOXICITY": ["cb_vpin300", "kr_vpin300", "cb_vpin60", "kr_vpin60"],
    # Engine A (chart), B (deeper book), F (regime), J (anticipatory) — Sledgehammer 1 research families
    "CHART2": ["a_vwap_dev", "a_atr_ratio_x_mom", "a_eff300", "a_range_pos", "a_div60"],
    "DEPTH2": ["b_depth30", "b_wall30", "b_absorb30", "b_cancel30"],
    "REGIME": ["f_meanrev", "f_mom_x_vol"],
    "ANTICIP": ["j_exhaust", "kalshi_lag30"],
    # Engine F derivatives (perpetual basis, funding, open interest, liquidations); needs --deriv exports
    "DERIV": ["f_basis", "f_basis_chg300", "f_funding", "f_oi_x_mom300", "f_liq_imb300"],
}
DERIV = None    # optional: set by load_deriv(); features stay None (missing flags) without it


def load_deriv(snap_paths, liq_paths):
    """Exports of derivatives.sqlite3: snapshots CSV (ts,venue,mark,index_px,funding,open_interest) and
    liquidations CSV (venue,ts,side,pos_side,size). Timestamps are local receipt times (observed <= ts)."""
    global DERIV
    d = {"basis": {}, "funding": {}, "oi": {}, "liq": []}
    for path in snap_paths:
        for r in csv.DictReader(gzip.open(path, "rt")):
            ts, v = float(r["ts"]), r["venue"]
            try:
                mark, idx = float(r["mark"]), float(r["index_px"])
                d["basis"].setdefault(v, Series())
                d["basis"][v].t.append(ts)
                d["basis"][v].v.append((mark / idx - 1) * 1e4)
            except (TypeError, ValueError, ZeroDivisionError):
                pass
            for key, col in (("funding", "funding"), ("oi", "open_interest")):
                try:
                    x = float(r[col])
                except (TypeError, ValueError):
                    continue
                d[key].setdefault(v, Series())
                d[key][v].t.append(ts)
                d[key][v].v.append(x)
    for path in liq_paths:
        for r in csv.DictReader(gzip.open(path, "rt")):
            try:
                d["liq"].append((float(r["ts"]), 1 if r["pos_side"] == "short" else -1, float(r["size"])))
            except (TypeError, ValueError):
                continue
    d["liq"].sort()
    d["liq_t"] = [x[0] for x in d["liq"]]
    DERIV = d
    return d


def deriv_features(T, sg, books):
    out = dict.fromkeys(GROUPS["DERIV"])
    if DERIV is None:
        return out
    def mean_at(key, t, age=120):
        vals = [ser.at(t, age) for ser in DERIV[key].values()]
        vals = [x for x in vals if x is not None]
        return sum(vals) / len(vals) if vals else None
    b, b0 = mean_at("basis", T), mean_at("basis", T - 300)
    if b is not None:
        out["f_basis"] = sg * b
        if b0 is not None:
            out["f_basis_chg300"] = sg * (b - b0)
    fu = mean_at("funding", T, age=900)
    if fu is not None:
        out["f_funding"] = sg * fu * 1e4
    chg = []
    for ser in DERIV["oi"].values():
        x, x0 = ser.at(T, 120), ser.at(T - 300, 120)
        if x and x0:
            chg.append((x / x0 - 1) * 1e4)
    mid = books.get(("coinbase", "mid"))
    m, m0 = (mid.at(T), mid.at(T - 300)) if mid else (None, None)
    if chg and m and m0 and m != m0:
        out["f_oi_x_mom300"] = (sum(chg) / len(chg)) * sg * (1 if m > m0 else -1)
    lo, hi = bisect.bisect_right(DERIV["liq_t"], T - 300), bisect.bisect_right(DERIV["liq_t"], T)
    if hi > lo:
        tot = sum(x[2] for x in DERIV["liq"][lo:hi])
        out["f_liq_imb300"] = sg * sum(x[1] * x[2] for x in DERIV["liq"][lo:hi]) / tot if tot else 0.0
    elif any(DERIV["liq_t"]) and DERIV["liq_t"][0] <= T - 300:
        out["f_liq_imb300"] = 0.0                    # covered period with no liquidations
    return out


def features(T, side, rows, times, d, books, cross):
    sg = 1 if side == "UP" else -1
    f = {}
    i, j30, j120 = (sc.last_at_or_before(times, d), sc.last_at_or_before(times, d - 30),
                    sc.last_at_or_before(times, d - 120))
    bk = sc.SIDES[side][2]
    b = rows[i][bk] if i >= 0 else None
    for name, j in (("k_mom30", j30), ("k_mom120", j120)):
        pb = rows[j][bk] if j >= 0 else None
        f[name] = None if b is None or pb is None else (b - pb) * 100
    for venue, pre in (("coinbase", "cb"), ("kraken", "kr")):
        mid = books.get((venue, "mid"))
        for lb in (5, 15, 30, 60):
            r = ret(mid, T, lb)
            f[f"{pre}_r{lb}"] = None if r is None else sg * r
        cvd = books.get((venue, "cvd"))
        for lb in (30, 60):
            r = ret(cvd, T, lb, log=False)
            f[f"{pre}_cvd{lb}"] = None if r is None else sg * r
        imb = books.get((venue, "imb_010"))
        v = imb.at(T) if imb else None
        f[f"{pre}_imb"] = None if v is None else sg * v
        bw, aw = books.get((venue, "top_bid_wall")), books.get((venue, "top_ask_wall"))
        bwv, awv = (bw.at(T) if bw else None), (aw.at(T) if aw else None)
        f[f"{pre}_wall"] = None if bwv is None or awv is None or bwv + awv == 0 else sg * (bwv - awv) / (bwv + awv)
    for prod, pre in (("ETH-USD", "eth"), ("SOL-USD", "sol")):
        for lb in (30, 60):
            r = ret(cross.get(prod), T, lb)
            f[f"{pre}_r{lb}"] = None if r is None else sg * r
    alts = [ret(cross.get(p), T, 60) for p in ("ETH-USD", "SOL-USD", "XRP-USD", "DOGE-USD", "BNB-USD")]
    alts = [a for a in alts if a is not None]
    f["alt_r60"] = sg * sum(alts) / len(alts) if len(alts) >= 3 else None
    btc60 = ret(cross.get("BTC-USD"), T, 60)
    f["btc_eth_div60"] = None if btc60 is None or f["eth_r60"] is None else sg * btc60 - f["eth_r60"]
    mid = books.get(("coinbase", "mid"))
    c15 = candles(mid, T, 15, 21) if mid else None
    c5 = candles(mid, T, 5, 22) if mid else None
    if c15:
        f["rsi15"] = sg * (rsi(c15[-15:]) - 50)
        m, sd = sum(c15[-20:]) / 20, np.std(c15[-20:])
        f["bb_z15"] = None if sd == 0 else sg * (c15[-1] - m) / sd
        f["macd15"] = sg * (ema(c15, 6) - ema(c15, 13))
        greens = 0
        for a, b2 in zip(c15[-6:-1], c15[-5:]):
            greens = greens + 1 if b2 > a else (greens - 1 if b2 < a else greens)
        f["green_run5"] = sg * greens
    else:
        f.update(rsi15=None, bb_z15=None, macd15=None, green_run5=None)
    f["ema9_21_5s"] = None if not c5 else sg * (ema(c5, 9) - ema(c5, 21))
    f.update(extra_features(T, sg, books, opens=T - d, k_mom120=f.get("k_mom120")))
    f.update(deriv_features(T, sg, books))
    # Kalshi touch microstructure for this contract: queue imbalance and microprice tilt (size-weighted mid - mid)
    r_now = rows[i] if i >= 0 else None
    if r_now is not None:
        ak, asz, bk2, bsz2 = sc.SIDES[side]
        a_, as_, b_, bs_ = r_now[ak], r_now[asz], r_now[bk2], r_now[bsz2]
        if None not in (a_, as_, b_, bs_) and as_ + bs_ > 0:
            f["k_qimb"] = (bs_ - as_) / (bs_ + as_)
            f["k_microtilt"] = ((a_ * bs_ + b_ * as_) / (bs_ + as_) - (a_ + b_) / 2) * 100
        else:
            f["k_qimb"] = f["k_microtilt"] = None
    else:
        f["k_qimb"] = f["k_microtilt"] = None
    # Order-flow toxicity (VPIN-style): one-sided share of executed volume over a window, signed toward this side
    for venue, pre in (("coinbase", "cb"), ("kraken", "kr")):
        b_s, s_s = books.get((venue, "buy_1s")), books.get((venue, "sell_1s"))
        for w in (60, 300):
            if not b_s or not s_s:
                f[f"{pre}_vpin{w}"] = None
                continue
            lo_i, hi_i = bisect.bisect_right(b_s.t, T - w), bisect.bisect_right(b_s.t, T)
            lo_j, hi_j = bisect.bisect_right(s_s.t, T - w), bisect.bisect_right(s_s.t, T)
            bv, sv = sum(b_s.v[lo_i:hi_i]), sum(s_s.v[lo_j:hi_j])
            f[f"{pre}_vpin{w}"] = None if bv + sv <= 0 or hi_i - lo_i < w * 0.5 else sg * (bv - sv) / (bv + sv)
    # Kalshi lag: BTC moved (z of 30 s return) but this side's mid did not follow yet
    km_now, km_then = (sc.mid(rows[i], side) if i >= 0 else None), (sc.mid(rows[j30], side) if j30 >= 0 else None)
    cb30 = f["cb_r30"]
    f["kalshi_lag30"] = None if cb30 is None or km_now is None or km_then is None else cb30 / 10 - (km_now - km_then) * 100
    return f


def window(ser, T, w):
    """Values of a per-second series observed in (T - w, T]."""
    if not ser:
        return []
    lo, hi = bisect.bisect_right(ser.t, T - w), bisect.bisect_right(ser.t, T)
    return ser.v[lo:hi]


def extra_features(T, sg, books, opens, k_mom120=None):
    """Engines A/B/F/J on Coinbase (chart, depth) with Kraken where noted. All inputs observed at or before T."""
    out = dict.fromkeys(GROUPS["CHART2"] + GROUPS["DEPTH2"] + GROUPS["REGIME"] + ["j_exhaust"])
    mid = books.get(("coinbase", "mid"))
    m300 = window(mid, T, 300)
    if len(m300) < 150:
        return out
    buy, sell = books.get(("coinbase", "buy_1s")), books.get(("coinbase", "sell_1s"))
    vol300 = [a + b for a, b in zip(window(buy, T, 300), window(sell, T, 300))]
    now = m300[-1]
    # A: VWAP deviation (bp), volatility expansion x momentum, trend efficiency, range position, divergence
    if len(vol300) == len(m300) and sum(vol300) > 0:
        vwap = sum(m * v for m, v in zip(m300, vol300)) / sum(vol300)
        out["a_vwap_dev"] = sg * (now / vwap - 1) * 1e4
    steps = [abs(b - a) for a, b in zip(m300[::15], m300[15::15])]
    m60 = m300[-60:]
    steps60 = [abs(b - a) for a, b in zip(m60[::15], m60[15::15])]
    net300 = now - m300[0]
    if steps and sum(steps) > 0:
        eff = abs(net300) / sum(steps)
        out["a_eff300"] = sg * (1 if net300 > 0 else -1) * eff
        if steps60 and k_mom120 is not None:
            out["a_atr_ratio_x_mom"] = (sum(steps60) / len(steps60)) / (sum(steps) / len(steps)) * k_mom120
    mk = window(mid, T, max(1.0, T - opens + 1))
    if mk:
        hi, lo = max(mk), min(mk)
        if hi > lo:
            pos = (now - lo) / (hi - lo)
            out["a_range_pos"] = sg * (pos - 0.5) * 2
            # F: mean reversion pressure at range extremes (contrarian sign)
            out["f_meanrev"] = -sg * (pos - 0.5) * 2 * (1 if abs(pos - 0.5) > 0.4 else 0)
    cvd = books.get(("coinbase", "cvd"))
    c60 = window(cvd, T, 60)
    if c60 and len(m60) > 1:
        r60, dc = m60[-1] - m60[0], c60[-1] - c60[0]
        sgn = lambda x: (x > 0) - (x < 0)
        out["a_div60"] = sg * (sgn(dc) - sgn(r60)) / 2
        v60 = vol300[-60:] if len(vol300) >= 120 else None
        if v60 is not None:
            prev = sum(vol300[-120:-60])
            if prev > 0:
                # J: exhaustion — a move on falling executed volume argues against continuation
                out["j_exhaust"] = -sg * sgn(r60) * max(0.0, 1 - sum(v60) / prev)
    if steps and k_mom120 is not None:
        long = window(mid, T, 1800)
        st_long = [abs(b - a) for a, b in zip(long[::15], long[15::15])]
        if st_long and sum(st_long) > 0:
            out["f_mom_x_vol"] = k_mom120 * (sum(steps) / len(steps)) / (sum(st_long) / len(st_long))
    # B: deeper book over 30 s (Coinbase 0.25% bands and walls; executed volume explains part of depth changes)
    bd, ad = books.get(("coinbase", "bid_025")), books.get(("coinbase", "ask_025"))
    bw, aw = books.get(("coinbase", "top_bid_wall")), books.get(("coinbase", "top_ask_wall"))
    b30, a30 = window(bd, T, 30), window(ad, T, 30)
    s30, by30 = sum(window(sell, T, 30)), sum(window(buy, T, 30))
    if len(b30) > 5 and len(a30) > 5 and b30[0] > 0 and a30[0] > 0 and b30[-1] > 0 and a30[-1] > 0:
        out["b_depth30"] = sg * (math.log(b30[-1] / b30[0]) - math.log(a30[-1] / a30[0]))
        tot = b30[-1] + a30[-1]
        out["b_cancel30"] = sg * (((b30[-1] - b30[0]) + s30) - ((a30[-1] - a30[0]) + by30)) / tot
    w_b, w_a = window(bw, T, 30), window(aw, T, 30)
    if len(w_b) > 5 and len(w_a) > 5:
        out["b_wall30"] = sg * ((w_b[-1] - w_b[0]) - (w_a[-1] - w_a[0]))
    m30 = m300[-30:]
    if s30 + by30 > 0 and len(m30) > 1:
        ret_bp = abs(m30[-1] / m30[0] - 1) * 1e4
        out["b_absorb30"] = sg * (s30 - by30) / (s30 + by30) * math.exp(-ret_bp / 2)
    return out


def late_exit(rows, times, t, side, paid, fm, outcome):
    """No executable bid at the horizon: the first LATER executable bid (fresh row, size >= 1, bid > 0) before the
    close, else the settlement value (1 if this contract won, else 0; no fee at settlement). None if unknown."""
    bk, sk = sc.SIDES[side][2], sc.SIDES[side][3]
    for j in range(bisect.bisect_left(times, t), len(rows)):
        r = rows[j]
        if sc.fresh(r) and r[bk] is not None and r[sk] is not None and r[sk] >= 1 and r[bk] > 0:
            return sc.exit_net(r[bk], paid, fm)
    if outcome not in (0, 1):
        return None
    won = (outcome == 1) == (side == "UP")
    return (1.0 if won else 0.0) - paid - sc.fee(paid, 1, fm)


def build(paths, books, cross):
    out = []
    for m in markets(paths, "2026-12-01T00:00:00+00:00", None):
        rows = m["rows"]
        if len(rows) < 100:
            continue
        times = [r["t"] for r in rows]
        opens = sc.epoch(m["opens_at"])
        d = 30.0
        while d + min(HORIZONS) < 899:
            i = sc.last_at_or_before(times, d)
            if i >= 0 and sc.fresh(rows[i]):
                for side in sc.SIDES:
                    bid, bsz = rows[i][sc.SIDES[side][2]], rows[i][sc.SIDES[side][3]]
                    if bid is None or bsz is None or bsz < 1:
                        continue
                    labels = {}
                    for h in HORIZONS:
                        if d + h < 899:
                            fb = hp.bid_at(rows, times, d + h, side, 899)
                            labels[h] = None if fb is None else hp.direction(fb - bid)
                    econ = {}
                    ak, asz = sc.SIDES[side][0], sc.SIDES[side][1]
                    ask0 = rows[i][ak]
                    for L in (3, 5, 10, 15):
                        k = sc.first_fresh_from(rows, times, d + L, d + L + 5,
                                                lambda r: r[ak] is not None and r[asz] is not None)
                        if k is None or ask0 is None or rows[k][ak] > ask0 + 1e-9 or rows[k][asz] < 1:
                            econ[L] = None                      # missed entry
                            continue
                        paid = rows[k][ak]
                        econ[L] = {"paid": paid, "fm": m["fee_multiplier"] or 1.0}   # str keys; horizons are int
                        for h in HORIZONS:
                            if d + L + h >= 899:
                                continue
                            xb = hp.bid_at(rows, times, d + L + h, side, 899)
                            econ[L][h] = None if xb is None else sc.exit_net(xb, paid, m["fee_multiplier"] or 1.0)
                            if xb is None:
                                econ[L][f"alt{h}"] = late_exit(rows, times, d + L + h, side, paid,
                                                               m["fee_multiplier"] or 1.0, m.get("outcome"))
                    out.append({"ticker": m["ticker"], "opens": m["opens_at"], "d": d, "side": side, "bid": bid,
                                "f": features(opens + d, side, rows, times, d, books, cross), "labels": labels,
                                "econ": econ})
            d += 30.0
    return out


def matrix(ss, cols):
    X = np.zeros((len(ss), 2 * len(cols)))
    for r, s in enumerate(ss):
        for c, name in enumerate(cols):
            v = s["f"].get(name)
            if v is None or not math.isfinite(v):
                X[r, len(cols) + c] = 1.0
            else:
                X[r, c] = v
    return X


def fit(X, y, l2=1.0, iters=400):
    mu, sd = X.mean(0), X.std(0) + 1e-9
    Z = (X - mu) / sd
    w, b = np.zeros(Z.shape[1]), 0.0
    for _ in range(iters):
        p = 1 / (1 + np.exp(-(Z @ w + b)))
        g = Z.T @ (p - y) / len(y) + l2 * w / len(y)
        w -= 0.5 * g
        b -= 0.5 * float((p - y).mean())
    model = lambda X2: 1 / (1 + np.exp(-(((X2 - mu) / sd) @ w + b)))
    model.params = {"mu": mu.tolist(), "sd": sd.tolist(), "w": w.tolist(), "b": b}
    return model


def export_model(train, cols, h, path):
    """Freeze the exact fitted model (same deterministic fit as evaluate()) for live shadow use."""
    tr = [s for s in train if s["labels"].get(h) in ("UP", "DOWN")]
    model = fit(matrix(tr, cols), np.array([s["labels"][h] == "UP" for s in tr], float))
    thr = float(np.quantile(np.abs(model(matrix(tr, cols)) - .5), 0.6))
    out = dict(model.params, features=cols, missing_flags=True, horizon_s=h, call_threshold=thr,
               train_markets=len({s["ticker"] for s in tr}), train_samples=len(tr))
    Path(path).write_text(json.dumps(out, indent=1))
    return model, thr


def evaluate(train, val, cols, h):
    tr = [s for s in train if s["labels"].get(h) in ("UP", "DOWN")]
    if len(tr) < 50:
        return None
    model = fit(matrix(tr, cols), np.array([s["labels"][h] == "UP" for s in tr], float))
    p_tr = model(matrix(tr, cols))
    thr = float(np.quantile(np.abs(p_tr - .5), 0.6))           # ~40% coverage on TRAIN
    vv = [s for s in val if s["labels"].get(h) is not None]
    p = model(matrix(vv, cols))
    c = w = 0
    brier = []
    nets = {L: [0.0, 0, 0] for L in (3, 5, 10, 15)}   # sum net, calls, filled
    per_market = {L: {} for L in (3, 5, 10, 15)}
    markets_ok = {}
    for s, pi in zip(vv, p):
        a = s["labels"][h]
        brier.append((pi - (a == "UP")) ** 2)
        if abs(pi - .5) < thr:
            continue
        ok = ("UP" if pi > .5 else "DOWN") == a
        if pi > .5:     # a long position exists only for a predicted RISE of this contract's bid
            for L, x in nets.items():
                e = s["econ"].get(L)
                x[1] += 1
                pm = per_market[L].setdefault(s["ticker"], [0.0, 0])
                pm[1] += 1
                if e is not None and e.get(h) is not None:
                    x[0] += e[h]
                    x[2] += 1
                    pm[0] += e[h]
        c += ok
        w += not ok
        x = markets_ok.setdefault(s["ticker"], [0, 0])
        x[0] += ok
        x[1] += 1
    n = c + w
    return {"calls": n, "correct": c, "wrong": w, "accuracy": round(c / n, 3) if n else None,
            "coverage": round(n / len(vv), 3) if vv else None, "brier": round(float(np.mean(brier)), 4),
            "markets_with_calls": len(markets_ok),
            "buy_calls_net_per_signal_by_delay": {L: (round(x[0] / x[1], 4) if x[1] else None) for L, x in nets.items()},
            "buy_calls_fill_rate_by_delay": {L: (round(x[2] / x[1], 3) if x[1] else None) for L, x in nets.items()},
            "buy_calls_net_per_signal_ci95_markets": {L: cluster_ci(per_market[L]) for L in (5, 10)},
            "calibration": calibration(p, [s["labels"][h] == "UP" for s in vv]),
            "net_by_confidence": net_by_confidence(vv, p, h)}


def net_by_confidence(vv, p, h):
    """BUY calls (predicted bid rise) by minimum probability: count, direction accuracy, net/signal at 5 s and 10 s."""
    out = {}
    for floor in (0.55, 0.60, 0.65, 0.70, 0.75):
        sel = [(s, pi) for s, pi in zip(vv, p) if pi >= floor]
        if not sel:
            continue
        acc = sum(s["labels"][h] == "UP" for s, _ in sel) / len(sel)
        row = {"n": len(sel), "markets": len({s["ticker"] for s, _ in sel}), "accuracy": round(acc, 3)}
        for L in (5, 10):
            nets = [((s["econ"].get(L) or {}).get(h)) for s, _ in sel]
            row[f"net{L}"] = round(sum(x for x in nets if x is not None) / len(sel), 4)
        out[str(floor)] = row
    return out


def calibration(p, y, bins=(0.0, 0.3, 0.4, 0.45, 0.5, 0.55, 0.6, 0.7, 1.01)):
    """Engine G: reliability by predicted-probability band (mean predicted vs observed frequency)."""
    out = []
    for lo, hi in zip(bins, bins[1:]):
        sel = [(pi, yi) for pi, yi in zip(p, y) if lo <= pi < hi]
        if sel:
            out.append({"band": f"{lo:.2f}-{min(hi, 1):.2f}", "n": len(sel),
                        "mean_p": round(sum(a for a, _ in sel) / len(sel), 3),
                        "observed": round(sum(b for _, b in sel) / len(sel), 3)})
    return out


def cluster_ci(pm, B=2000, seed=3):
    """95% bootstrap CI of sum(net)/sum(calls), resampling whole markets (overlapping calls are not independent)."""
    import random
    keys = list(pm)
    if len(keys) < 5:
        return None
    rnd = random.Random(seed)
    vals = []
    for _ in range(B):
        a = n = 0.0
        for _k in keys:
            x = pm[keys[rnd.randrange(len(keys))]]
            a += x[0]
            n += x[1]
        vals.append(a / n if n else 0.0)
    vals.sort()
    return [round(vals[int(.025 * B)], 4), round(vals[int(.975 * B) - 1], 4)]


def leadlag(paths, books):
    """Correlation of 1 s Kalshi UP-mid changes with 1 s exchange mid returns at lags 0..15 s (positive = exchange
    leads), using exchange sample time vs Kalshi quote time."""
    acc = {}
    for m in markets(paths, "2026-12-01T00:00:00+00:00", None):
        rows = m["rows"]
        times = [r["t"] for r in rows]
        opens = sc.epoch(m["opens_at"])
        km = []
        for t in range(0, 896):
            i = sc.last_at_or_before(times, t)
            km.append(sc.mid(rows[i], "UP") if i >= 0 and sc.fresh(rows[i]) and t - times[i] <= 1.5 else None)
        dk = [None if a is None or b is None else b - a for a, b in zip(km, km[1:])]
        for venue in ("coinbase", "kraken"):
            mid = books.get((venue, "mid"))
            if not mid:
                continue
            ex = [mid.at(opens + t, 1.5) for t in range(0, 896)]
            dx = [None if a is None or b is None else math.log(b / a) for a, b in zip(ex, ex[1:])]
            for lag in range(-5, 16):
                a = acc.setdefault((venue, lag), [0.0, 0.0, 0.0])
                for t in range(len(dk)):
                    j = t - lag
                    if 0 <= j < len(dx) and dk[t] is not None and dx[j] is not None:
                        a[0] += dk[t] * dx[j]
                        a[1] += dk[t] ** 2
                        a[2] += dx[j] ** 2
    return {f"{v} lag {lag:+d}s": round(a[0] / math.sqrt(a[1] * a[2]), 4) if a[1] and a[2] else None
            for (v, lag), a in sorted(acc.items())}


def flow_summary(books):
    out = {}
    for venue in ("coinbase", "kraken"):
        b, s = books.get((venue, "buy_1s")), books.get((venue, "sell_1s"))
        if b and s:
            out[venue] = {"aggressor_buy_btc": round(sum(b.v), 2), "aggressor_sell_btc": round(sum(s.v), 2),
                          "seconds": len(b.v),
                          "buy_share": round(sum(b.v) / (sum(b.v) + sum(s.v)), 3) if sum(b.v) + sum(s.v) else None}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kalshi", nargs="+", required=True)
    ap.add_argument("--books", nargs="+", required=True)
    ap.add_argument("--cross", nargs="+", required=True)
    ap.add_argument("--split", default="2026-12-01T14:00:00+00:00")
    ap.add_argument("--out", required=True)
    ap.add_argument("--export-tox", help="write the frozen TOXICITY 300 s model parameters to this JSON file")
    ap.add_argument("--export-group", help="GROUP:HORIZON:path — freeze any feature group's fitted model (TRAIN only)")
    a = ap.parse_args()
    books, cross = load_books(a.books), load_cross(a.cross)
    ss = build(a.kalshi, books, cross)
    train = [s for s in ss if s["opens"] < a.split]
    val = [s for s in ss if s["opens"] >= a.split]
    sets = {name: cols for name, cols in GROUPS.items()}
    sets["CB+KR"] = GROUPS["COINBASE"] + GROUPS["KRAKEN"]
    sets["BASE+CB+KR"] = GROUPS["BASE"] + sets["CB+KR"]
    sets["BASE+FLOW"] = GROUPS["BASE"] + GROUPS["FLOW"]
    sets["BASE+ALTS"] = GROUPS["BASE"] + GROUPS["ALTS"]
    sets["BASE+CANDLES"] = GROUPS["BASE"] + GROUPS["CANDLES"]
    sets["BASE+FLOW+KMICRO"] = GROUPS["BASE"] + GROUPS["FLOW"] + GROUPS["KMICRO"]
    sets["BASE+FLOW+TOXICITY"] = GROUPS["BASE"] + GROUPS["FLOW"] + GROUPS["TOXICITY"]
    sets["BASE+TOX"] = GROUPS["BASE"] + GROUPS["TOXICITY"]
    sets["BASE+TOX+CHART2"] = sets["BASE+TOX"] + GROUPS["CHART2"]
    sets["BASE+TOX+DEPTH2"] = sets["BASE+TOX"] + GROUPS["DEPTH2"]
    sets["BASE+TOX+REGIME+ANTICIP"] = sets["BASE+TOX"] + GROUPS["REGIME"] + GROUPS["ANTICIP"]
    sets["BASE+TOX+A+B+F+J"] = sets["BASE+TOX"] + GROUPS["CHART2"] + GROUPS["DEPTH2"] + GROUPS["REGIME"] + GROUPS["ANTICIP"]
    sets["ALL"] = sum(GROUPS.values(), [])
    rep = {"study": "XEX cross-exchange/cross-crypto/order-flow/candle forecasts of Kalshi bid direction (research)",
           "train_markets": len({s["ticker"] for s in train}), "validation_markets": len({s["ticker"] for s in val}),
           "split": a.split, "results": {}, "rule_MOM120_12c_validation": {}, "flow": flow_summary(books)}
    for name, cols in sets.items():
        rep["results"][name] = {str(h): evaluate(train, val, cols, h) for h in HORIZONS}
    for h in HORIZONS:
        c = w = n = 0
        for s in val:
            lab = s["labels"].get(h)
            if lab is None:
                continue
            n += 1
            x = s["f"]["k_mom120"]
            if x is None or abs(x) < 12:
                continue
            ok = ("UP" if x > 0 else "DOWN") == lab
            c += ok
            w += not ok
        rep["rule_MOM120_12c_validation"][str(h)] = {"calls": c + w, "accuracy": round(c / (c + w), 3) if c + w else None,
                                                    "coverage": round((c + w) / n, 3) if n else None}
    if a.export_group:
        grp, hz, path = a.export_group.split(":", 2)
        cols = sets[grp] if grp in sets else GROUPS[grp]
        _, thr = export_model(train, cols, int(hz), path)
        rep["exported_group"] = {"group": grp, "horizon": int(hz), "path": path, "call_threshold": thr}
    if a.export_tox:
        _, thr = export_model(train, GROUPS["TOXICITY"], 300, a.export_tox)
        rep["exported_tox"] = {"path": a.export_tox, "call_threshold": thr}
    rep["leadlag_1s"] = leadlag(a.kalshi, books)
    Path(a.out).write_text(json.dumps(rep, indent=1))
    print("train/val markets", rep["train_markets"], rep["validation_markets"])
    for name, v in rep["results"].items():
        print(f"{name:13s}", "  ".join(f"{h}: {x['accuracy']} cov {x['coverage']} B {x['brier']}" if x else f"{h}: -"
                                      for h, x in v.items()))
    print("MOM120_12c   ", rep["rule_MOM120_12c_validation"])
    print("flow", rep["flow"])
    print("leadlag", {k: v for k, v in rep["leadlag_1s"].items() if any(f"lag {x}s" in k for x in ("+0", "+1", "+2", "+3", "+5", "+10", "-2"))})


if __name__ == "__main__":
    main()
