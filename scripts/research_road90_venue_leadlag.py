"""Venue-to-venue lead-lag measurement from the local xvenue capture (R90-236, command 90215).

Descriptive measurement only; no assumed leader; no Kalshi data; no protected outcomes; nothing is fitted or tuned.
For each ordered venue pair (A, B) it correlates A's 1-second log return at t with B's return at t+L for
L in -5..+5 s, against a shuffle control (B's series circularly shifted by SHIFT_S). A pair is reported as
"A leads" only when the peak positive-lag correlation exceeds the control and the peak is at L > 0.
"""
from __future__ import annotations

import math
import random
import sqlite3
from pathlib import Path

LAGS = list(range(-5, 6))
SHIFT_S = 600
STALE_S = 5


def load_prices(db_path: Path) -> dict:
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
    try:
        rows = db.execute("SELECT ts, venue, last_px FROM xv_seconds ORDER BY venue, ts").fetchall()
    finally:
        db.close()
    out: dict = {}
    for ts, venue, px in rows:
        out.setdefault(venue, {})[int(ts)] = float(px)
    return out


def grid(series: dict, t0: int, t1: int) -> list:
    """1-second last-price grid, forward-filled at most STALE_S seconds (older values are missing)."""
    vals, last, last_t = [], None, None
    for t in range(t0, t1 + 1):
        if t in series:
            last, last_t = series[t], t
        vals.append(last if last is not None and last_t is not None and t - last_t <= STALE_S else None)
    return vals


def returns(px: list) -> list:
    out = [None]
    for i in range(1, len(px)):
        a, b = px[i - 1], px[i]
        out.append(math.log(b / a) if a and b and a > 0 and b > 0 else None)
    return out


def corr_at(x: list, y: list, lag: int):
    pairs = []
    n = len(x)
    for i in range(n):
        j = i + lag
        if 0 <= j < n and x[i] is not None and y[j] is not None:
            pairs.append((x[i], y[j]))
    if len(pairs) < 30:
        return None, len(pairs)
    mx = sum(p[0] for p in pairs) / len(pairs)
    my = sum(p[1] for p in pairs) / len(pairs)
    sxy = sum((p[0] - mx) * (p[1] - my) for p in pairs)
    sxx = sum((p[0] - mx) ** 2 for p in pairs)
    syy = sum((p[1] - my) ** 2 for p in pairs)
    if sxx <= 0 or syy <= 0:
        return None, len(pairs)
    return sxy / math.sqrt(sxx * syy), len(pairs)


def pair_profile(ra: list, rb: list) -> dict:
    if len(rb) < 2 * SHIFT_S:   # a shuffle control needs room to shift; without it no verdict is allowed
        return {"profile": {}, "peak_lag_s": None, "verdict": "insufficient_data"}
    shifted = rb[SHIFT_S:] + rb[:SHIFT_S]
    prof = {}
    for L in LAGS:
        c, n = corr_at(ra, rb, L)
        cs, _ = corr_at(ra, shifted, L)
        prof[L] = {"corr": None if c is None else round(c, 4), "n": n, "control": None if cs is None else round(cs, 4)}
    valid = {L: v for L, v in prof.items() if v["corr"] is not None}
    if not valid:
        return {"profile": prof, "peak_lag_s": None, "verdict": "insufficient_data"}
    peak = max(valid, key=lambda L: abs(valid[L]["corr"]))
    excess = valid[peak]["corr"] - (valid[peak]["control"] or 0.0)
    # significance: three standard errors of a correlation over n pairs (1/sqrt(n) each), so noise is not a lead
    thresh = 3.0 / math.sqrt(valid[peak]["n"])
    if peak > 0 and excess > thresh and valid[peak]["corr"] > thresh:
        verdict = "A_leads_B"
    elif peak < 0 and excess > thresh and valid[peak]["corr"] > thresh:
        verdict = "B_leads_A"
    else:
        verdict = "no_clear_lead"
    return {"profile": prof, "peak_lag_s": peak, "peak_corr": valid[peak]["corr"], "verdict": verdict}


def analyse(db_path: Path) -> dict:
    series = load_prices(db_path)
    if not series:
        return {"status": "no_data"}
    t0 = min(min(s) for s in series.values())
    t1 = max(max(s) for s in series.values())
    rets = {v: returns(grid(s, t0, t1)) for v, s in series.items()}
    result = {"span_s": t1 - t0, "venues": sorted(rets), "pairs": {}}
    venues = sorted(rets)
    for a in venues:
        for b in venues:
            if a != b:
                result["pairs"][f"{a}->{b}"] = pair_profile(rets[a], rets[b])
    return result


if __name__ == "__main__":
    import json
    import sys
    p = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home() / "dual-ai-alerts" / "xvenue" / "xvenue.sqlite3"
    print(json.dumps(analyse(p), indent=1))
