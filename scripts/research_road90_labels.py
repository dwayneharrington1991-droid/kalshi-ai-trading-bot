"""Frozen label definitions for ROAD TO 90 (command 90182). DEVELOPMENT ONLY, research only.

90182 approves these as the replacement specification for the unavailable 90151 wording. Each label is an
EXPERIMENTAL research definition. None is the universal definition of a reversal. Every label is a pure function of
data at or after the decision time t0 (the label is the future; features must never read it).

L_ASK_RISE_2C   (existing Engine J label): executable ask rises by >= 0.02 at some time in (t0, t0+15].
L_EXEC_REVERSAL: executable bid falls by >= 0.02 below the bid at t0 at some time in (t0, t0+H].
L_SCALP_PROFIT:  some executable exit bid in (t0, t0+H] satisfies bid - entry_ask - fee/100 > 0, with fee_cents at the
                 exit price (repository formula, not verified against the official schedule).
L_SETTLE_REVERSAL: the official settlement is contrary to the side favoured at t0 (favoured side = YES if mid > 0.5).
WARNING:        a warning at tw with tw < t_onset and 5 <= t_onset - tw <= 120, where t_onset is the first time
                 L_ASK_RISE_2C occurs. Warnings after onset are not anticipatory.

Prices are dollars in [0, 1]. Series are lists of (time, price) sorted by time. Only observed prices are used.
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_ledger as L  # noqa: E402

ASK_RISE_DELTA = 0.02
ASK_RISE_WINDOW_S = 15.0
REV_DELTA = 0.02
WARNING_MIN_LEAD_S = 5.0
WARNING_MAX_LEAD_S = 120.0

DEFINITIONS = {
    "L_ASK_RISE_2C": {"delta": ASK_RISE_DELTA, "window_s": ASK_RISE_WINDOW_S, "series": "executable_ask"},
    "L_EXEC_REVERSAL": {"delta": REV_DELTA, "series": "executable_bid", "reference": "bid_at_t0"},
    "L_SCALP_PROFIT": {"fee": "ledger.fee_cents(exit_price)", "series": "executable_bid"},
    "L_SETTLE_REVERSAL": {"favoured": "YES if mid>0.5 else NO", "source": "official settlement result"},
    "WARNING": {"min_lead_s": WARNING_MIN_LEAD_S, "max_lead_s": WARNING_MAX_LEAD_S, "onset": "L_ASK_RISE_2C"},
}


def registered_digest() -> str:
    blob = json.dumps({"definitions": DEFINITIONS, "fee_formula": "research_road90_ledger.fee_cents"},
                      sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _window(series, t0: float, end: float):
    return [(t, p) for t, p in series if t0 < t <= end]


def ask_rise_2c(ask_series, t0: float) -> float | None:
    """Time of first onset in (t0, t0+15] or None. Start price is the ask at t0 (last observed at or before t0)."""
    start = _last_at_or_before(ask_series, t0)
    if start is None:
        return None
    for t, p in _window(ask_series, t0, t0 + ASK_RISE_WINDOW_S):
        if p - start >= ASK_RISE_DELTA - 1e-12:
            return t
    return None


def exec_reversal(bid_series, t0: float, horizon_s: float) -> bool:
    start = _last_at_or_before(bid_series, t0)
    if start is None:
        return False
    return any(start - p >= REV_DELTA - 1e-12 for _, p in _window(bid_series, t0, t0 + horizon_s))


def scalp_profit(bid_series, entry_ask: float, t0: float, horizon_s: float) -> bool:
    if not (0.0 < entry_ask < 1.0):
        return False
    for _, bid in _window(bid_series, t0, t0 + horizon_s):
        if not (0.0 < bid < 1.0):
            continue
        fee = L.fee_cents(bid) / 100.0
        if bid - entry_ask - fee > 1e-12:
            return True
    return False


def settle_reversal(mid_at_t0: float, result: str | None) -> bool | None:
    """None when no official yes/no result exists (never a guess)."""
    if result not in ("yes", "no") or not (0.0 <= mid_at_t0 <= 1.0):
        return None
    favoured = "yes" if mid_at_t0 > 0.5 else "no"
    return result != favoured


def is_anticipatory(tw: float, t_onset: float | None) -> bool:
    if t_onset is None:
        return False
    lead = t_onset - tw
    return WARNING_MIN_LEAD_S <= lead <= WARNING_MAX_LEAD_S


def _last_at_or_before(series, t):
    last = None
    for ts, p in series:
        if ts <= t:
            last = p
        else:
            break
    return last
