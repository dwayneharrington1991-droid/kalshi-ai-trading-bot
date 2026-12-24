"""Remaining detectors with matched baselines (DEVELOPMENT ONLY; fixed rules, not fitted).

Detectors, each causal (uses only observations at or before the decision time t), evaluated on the SAME candidate set:
  vol_expansion     : std of 15 s side-mid changes over the last 60 s >= 2 x the std over the prior 300 s
  settle_accel      : mid(t) - 2*mid(t-30) + mid(t-60) >= +0.02 (side-up acceleration toward the target)
  absorption_top    : side mid fell >= 1c over the last 30 s while the best-level size on that side grew >= 50%
                      (TOP-LEVEL PROXY: full depth is not in the bundle)
  wall_depletion_top: best-level size on the side fell >= 60% within 10 s with the best price unchanged (TOP-LEVEL PROXY)
  liquidity_sweep   : best bid >= 3c above the prior 120 s low, and the low was <= the prior low within the last 60 s
Matched baseline: momentum_60s (side mid up >= 2c over 60 s) and the unconditioned base rate, on the same candidates.
Label: side-bid touches entry_ask + 25c within 180 s (the touch label). Lift = hit rate when flagged minus hit rate on
all candidates. A market-level bootstrap gives a 95% interval for each lift. Thresholds are NOT tuned on outcomes.
"""
from __future__ import annotations

import bisect
import random
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_dev_bid as dev  # noqa: E402

BUNDLE = HERE.parents[1] / "handoff" / "dev_bundle_20261205" / "kalshi.jsonl.gz"
HOLD_FRAC = 0.7
TOUCH_C = 0.25
HORIZON = 180.0


def side_series(mk, side):
    idx = mk["idx"]
    bcol, acol, bscol, ascol = (("ub", "ua", "ubs", "uas") if side == "UP" else ("db", "da", "dbs", "das"))
    rows = mk["rows"]
    t = rows[:, idx["t"]]
    b = rows[:, idx[bcol]]; a = rows[:, idx[acol]]
    bs = rows[:, idx[bscol]]; as_ = rows[:, idx[ascol]]
    ok = np.isfinite(b) & np.isfinite(a) & (b > 0) & (a > 0)
    return t[ok], b[ok], a[ok], bs[ok], as_[ok]


def _at(times, values, tt):
    i = bisect.bisect_right(times, tt) - 1
    return None if i < 0 else values[i]


def features(times, bids, asks, bsz, t):
    """Causal features at decision time t for one side; returns dict or None if not enough history."""
    mids = [(b + a) / 2 for b, a in zip(bids, asks)]
    m = _at(times, mids, t)
    if m is None or t - times[0] < 300:
        return None
    last = bisect.bisect_right(times, t)
    # 15 s grid of mid changes
    def mid_at(tt):
        return _at(times, mids, tt)
    g_now = [mid_at(t - k * 15) for k in range(0, 21)]
    if any(v is None for v in g_now):
        return None
    d = np.diff(np.array(g_now[::-1]))           # 15 s changes, oldest -> newest (20 values)
    recent, prior = d[-4:], d[:-4]
    vol_ratio = (np.std(recent) / np.std(prior)) if np.std(prior) > 1e-9 else None
    m30, m60 = mid_at(t - 30), mid_at(t - 60)
    accel = (m - 2 * m30 + m60) if (m30 is not None and m60 is not None) else None
    m_prev30 = mid_at(t - 30)
    d30 = (m - m_prev30) if m_prev30 is not None else None
    mom60 = (m - m60) if m60 is not None else None
    # top-level sizes and prices
    b_now = _at(times, bids, t); s_now = _at(times, bsz, t)
    s30 = _at(times, bsz, t - 30); b30 = _at(times, bids, t - 30)
    s10 = _at(times, bsz, t - 10); b10 = _at(times, bids, t - 10)
    # liquidity sweep on bids: prior 120 s low (excluding last 60 s) and recent low
    win = [(tt, bb) for tt, bb in zip(times, bids) if t - 120 <= tt <= t]
    prior_low = min((bb for tt, bb in win if tt < t - 60), default=None)
    recent_low = min((bb for tt, bb in win if tt >= t - 60), default=None)
    sweep = None
    if prior_low is not None and recent_low is not None and b_now is not None:
        sweep = bool((b_now >= prior_low + 0.03) and (recent_low <= prior_low))
    return {
        "vol_expansion": None if vol_ratio is None else bool(vol_ratio >= 2.0),
        "settle_accel": None if accel is None else bool(accel >= 0.02),
        "absorption_top": None if (d30 is None or s30 is None or s_now is None) else
            bool(d30 <= -0.01 and s30 > 0 and s_now >= 1.5 * s30),
        "wall_depletion_top": None if (s10 is None or s_now is None or b10 is None or b_now is None) else
            bool(s10 > 0 and s_now <= 0.4 * s10 and abs(b_now - b10) < 1e-9),
        "liquidity_sweep": sweep,
        "momentum_60s": None if mom60 is None else bool(mom60 >= 0.02),
    }


def candidates(markets):
    out = []
    for mk in markets:
        for side in ("UP", "DOWN"):
            t, b, a, bs, as_ = side_series(mk, side)
            if len(t) < 30:
                continue
            tl = t.tolist(); bl = b.tolist(); al = a.tolist(); bsl = bs.tolist()
            for j in range(len(tl)):
                tt = tl[j]
                entry = al[j]
                if not (0.20 <= entry <= 0.65):
                    continue
                f = features(tl, bl, al, bsl, tt)
                if f is None:
                    continue
                end_t = tt + HORIZON
                if tl[-1] < end_t:
                    continue
                idx_end = bisect.bisect_right(tl, end_t) - 1
                fut = bl[j + 1:idx_end + 1]
                hit = int(bool(fut) and max(fut) >= entry + TOUCH_C - 1e-9)
                out.append({"market": mk["ticker"], "side": side, "t": tt, "hit": hit, **f})
    return out


def summarize(cands, market_split):
    names = ["vol_expansion", "settle_accel", "absorption_top", "wall_depletion_top", "liquidity_sweep", "momentum_60s"]
    res = {}
    base = [c for c in cands if c["hit"] is not None]
    for name in names:
        flagged = [c for c in base if c.get(name) is True]
        unflagged = [c for c in base if c.get(name) is False]
        hit_f = np.mean([c["hit"] for c in flagged]) if flagged else None
        hit_all = np.mean([c["hit"] for c in base]) if base else None
        lift = None if hit_f is None else hit_f - hit_all
        # market-level bootstrap of the lift
        markets = sorted({c["market"] for c in base})
        by_m = {m: [c for c in base if c["market"] == m] for m in markets}
        rng = random.Random(0)
        lifts = []
        for _ in range(1000):
            samp = [rng.choice(markets) for _ in markets]
            fl = [c for m in samp for c in by_m[m] if c.get(name) is True]
            al = [c for m in samp for c in by_m[m]]
            if fl and al:
                lifts.append(np.mean([c["hit"] for c in fl]) - np.mean([c["hit"] for c in al]))
        ci = [round(float(np.quantile(lifts, .025)), 4), round(float(np.quantile(lifts, .975)), 4)] if lifts else None
        res[name] = {"flagged_n": len(flagged), "flagged_markets": len({c["market"] for c in flagged}),
                     "hit_flagged": None if hit_f is None else round(float(hit_f), 4),
                     "hit_all_candidates": None if hit_all is None else round(float(hit_all), 4),
                     "lift": None if lift is None else round(float(lift), 4), "lift_ci95_market_bootstrap": ci,
                     "unflagged_n": len(unflagged)}
    return res


def run():
    markets = dev.load(BUNDLE)
    cut = int(len(markets) * HOLD_FRAC)
    cands = candidates(markets)
    test_tickers = {m["ticker"] for m in markets[cut:]}
    hold = [c for c in cands if c["market"] in test_tickers]
    return {"status": "development_only", "candidates_all": len(cands), "candidates_holdout": len(hold),
            "all": summarize(cands, None), "holdout": summarize(hold, None),
            "limits": ["absorption_top and wall_depletion_top use the best level only; full-depth walls need depth history not in the bundle",
                       "thresholds are fixed rules chosen before evaluation, not tuned on outcomes; no multiple-testing correction",
                       "hit = side bid touches entry + 25c within 180 s (touch label; bid path only)"]}


if __name__ == "__main__":
    import json
    print(json.dumps(run(), indent=1))
