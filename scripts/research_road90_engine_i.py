"""Engine I adapter: cross-venue lead-lag features with venue receipt times (research only).

Reads a cross-venue capture (xv_seconds: ts, venue, last_px, vwap, buy, sell, n, max_lag) read-only. For a decision
time t and each venue it takes the newest one-second row at or before t (its receipt time), its age, and the venue
price change over 1 s and 2 s. A venue is fresh when that row is at most MAX_AGE_S old.

Output: EngineOutput with input receipts per venue. Probability is ALWAYS an abstention, because no registered lead-lag
probability model exists (the 2026-12-02 status records only a 1–2 s lead that is gone by 3 s). The features are
returned to the caller separately; they are not carried in the record.
"""
from __future__ import annotations

import bisect
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_engine_interface as I  # noqa: E402

MAX_AGE_S = 2.0
HORIZON_S = 5
VERSION = "xvenue-leadlag-features/1"


def load(path: Path) -> dict:
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    try:
        rows = db.execute("SELECT ts, venue, last_px, max_lag FROM xv_seconds ORDER BY venue, ts").fetchall()
    finally:
        db.close()
    out: dict = {}
    for ts, venue, px, lag in rows:
        s = out.setdefault(venue, {"t": [], "px": [], "lag": []})
        s["t"].append(ts); s["px"].append(px); s["lag"].append(lag)
    return out


def _at_or_before(series: dict, t: float):
    i = bisect.bisect_right(series["t"], t) - 1
    return i if i >= 0 else None


def features(venues: dict, t: float) -> dict:
    feats = {}
    for venue, s in venues.items():
        i = _at_or_before(s, t)
        if i is None:
            feats[venue] = None
            continue
        age = t - s["t"][i]
        def ret(k):
            j = _at_or_before(s, t - k)
            return None if j is None else s["px"][i] - s["px"][j]
        feats[venue] = {"receipt_t": s["t"][i], "age_s": age, "px": s["px"][i], "max_lag": s["lag"][i],
                        "ret_1s": ret(1), "ret_2s": ret(2), "fresh": age <= MAX_AGE_S}
    return feats


def emit(venues: dict, market_ticker: str, side: str, decision_t: float, emitted_at: float) -> I.EngineOutput:
    feats = features(venues, decision_t)
    receipts = {f"venue_{v}": f["receipt_t"] for v, f in feats.items() if f and f["receipt_t"] <= decision_t}
    common = dict(engine_id="I", engine_version=VERSION, model_digest=None, market_ticker=market_ticker, side=side,
                  decision_t=decision_t, emitted_at=emitted_at, input_receipts=receipts or {"venue_none": decision_t},
                  horizon_s=HORIZON_S)
    if not any(f and f["fresh"] for f in feats.values()):
        return I.make(**common, probability=None, abstain=True, abstain_reason="no_fresh_venue")
    return I.make(**common, probability=None, abstain=True, abstain_reason="no_registered_model")
