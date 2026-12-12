"""FLIP V1 research predictor and scorer (command 90205). RESEARCH ONLY. Follows docs/ROAD90_FLIP_V1_SPEC.md exactly.

Predicts: a cheap executable contract (0-10 cents) will reach entry + TARGET_C cents at its executable exit bid
within the horizon, before significant appreciation (>= 1 cent above entry) begins. Shadow only, never actionable.
"""
from __future__ import annotations

import bisect
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_ledger as LG  # noqa: E402

MODEL_ID = "flip_v1_rule"
HORIZONS = (10, 15, 20)
CHEAP_MAX_C = 10.0
TRIGGER_RISE_C = 0.5
OPP_MAX_C = 0.5
MAX_ALREADY_C = 3.0
TARGET_C = 3.0
ONSET_C = 1.0
MAX_RECORD_LAG_S = 30.0    # processing-time guard against backfill (not a feed-lag bound)
COOLDOWN_S = 10.0


def side_quotes(side: str, yes_bid: float, yes_ask: float) -> tuple:
    """(executable ask, executable bid) in cents for side S. NO ask = 1 - YES bid; NO bid = 1 - YES ask."""
    if side == "yes":
        return yes_ask * 100.0, yes_bid * 100.0
    return (1.0 - yes_bid) * 100.0, (1.0 - yes_ask) * 100.0


class FlipV1Rule:
    def __init__(self):
        self.hist: dict = {}

    def update(self, ticker: str, t: float, yes_bid: float, yes_ask: float):
        h = self.hist.setdefault(ticker, [])
        h.append((t, yes_bid, yes_ask))
        while h and t - h[0][0] > 6.0:
            h.pop(0)
        old = [x for x in h if t - x[0] >= 5.0]
        if not old:
            return None
        _, ob, oa = old[-1]
        for side in ("yes", "no"):
            ask_now, _ = side_quotes(side, yes_bid, yes_ask)
            ask_then, _ = side_quotes(side, ob, oa)
            opp = "no" if side == "yes" else "yes"
            oppn, _ = side_quotes(opp, yes_bid, yes_ask)
            oppt, _ = side_quotes(opp, ob, oa)
            if not (0.0 < ask_now <= CHEAP_MAX_C):
                continue
            rise = ask_now - ask_then
            if rise >= TRIGGER_RISE_C and (oppn - oppt) < OPP_MAX_C and (ask_now - ask_then) < MAX_ALREADY_C:
                return {"side": side, "entry_ask_c": round(ask_now, 3), "target_c": round(ask_now + TARGET_C, 3),
                        "rise_c": round(rise, 3)}
        return None


def record_v1(ledger: Path, ticker: str, t: float, cand: dict, now: float | None = None) -> list:
    now = time.time() if now is None else now
    if now - t > MAX_RECORD_LAG_S:
        raise LG.LedgerRefused(f"retrospective V1 record refused: {now - t:.1f} s after decision")
    out = []
    for h in HORIZONS:
        out.append(LG.record_prediction(ledger, {
            "market": ticker, "side": cand["side"], "decision_t": t, "horizon_s": h,
            "target": f"attain_entry_plus_{TARGET_C:g}c_exit_bid", "model_id": MODEL_ID,
            "entry_ask_c": cand["entry_ask_c"], "target_c": cand["target_c"], "recorded_at": now,
            "engines": ["flip_v1_rule"], "status_note": "shadow_unvalidated"}))
    return out


def classify(ask_series, bid_series, decision_t: float, horizon_s: float, entry_c: float, target_c: float,
             now: float) -> dict:
    """ask_series / bid_series: [(t, dollars)] for the side. Predetermined V1 definitions (see spec)."""
    if now < decision_t + horizon_s:
        return {"status": "pending"}
    if not ask_series or ask_series[-1][0] < decision_t + horizon_s + 5.0:
        return {"status": "unresolvable"}
    times = [t for t, _ in ask_series]
    end = bisect.bisect_right(times, decision_t + horizon_s)
    win_a = [(t, p * 100.0) for t, p in ask_series if decision_t < t <= decision_t + horizon_s]
    btimes = [t for t, _ in bid_series]
    bi0 = bisect.bisect_right(btimes, decision_t) - 1
    if bi0 < 0:
        return {"status": "unresolvable"}
    win_b = [(t, p * 100.0) for t, p in bid_series if decision_t < t <= decision_t + horizon_s]
    onset = next((t for t, a in win_a if a >= entry_c + ONSET_C - 1e-9), None)
    ai0 = bisect.bisect_right(times, decision_t) - 1
    if ai0 >= 0 and ask_series[ai0][1] * 100.0 >= entry_c + ONSET_C - 1e-9:
        return {"status": "late"}
    attain = next((t for t, b in win_b if b >= target_c - 1e-9), None)
    if attain is None:
        return {"status": "incorrect", "onset_t": onset}
    gross = next(b for t, b in win_b if t == attain) - entry_c
    return {"status": "attained", "attain_t": attain, "anticipated": onset is None or onset > decision_t,
            "advance_warning_s": round((onset or attain) - decision_t, 3), "gross_c": round(gross, 3)}
