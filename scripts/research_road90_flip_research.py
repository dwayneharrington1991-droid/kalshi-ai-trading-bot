"""Anticipatory FLIP research candidate, v0 (R90-201 / 90201). RESEARCH ONLY. Unvalidated. Never actionable.

Rule (fast path, no model): for each market, look at the executable ask of each side over the last 5 seconds.
  candidate FLIP AWAY from side S when S's executable ask rose by at least RISE_C cents in 5 s while the opposite
  side's executable ask rose by less than OPP_MAX_C cents in the same window (the opposite side has not confirmed).
Each candidate is recorded as a timestamped prospective prediction for horizons 10, 15 and 20 seconds, in the
protected-research ledger (v2, hash chained). Abstains when either side's ask history is missing. Records are
refused unless recorded within MAX_RECORD_LAG_S of their decision time, so nothing is recorded retrospectively.

The rule has not been validated. Its records are shadow predictions only; the Telegram gate stays closed.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_ledger as LG  # noqa: E402

MODEL_ID = "flip_rule_v0"
HORIZONS = (10, 15, 20)
RISE_C = 1.0          # cents
OPP_MAX_C = 0.5       # cents
# Processing-time guard against batch backfill. It is NOT a feed-lag guard: the recorder runs seconds behind live, so a
# 2 s bound refused most valid candidates (90201). Anything recorded later than this is treated as retrospective.
MAX_RECORD_LAG_S = 30.0
COOLDOWN_S = 10.0      # one prospective candidate per market and side per episode (duplicate suppression)
# Executable-price bands in cents (requested): 0.1-0.5, 0.5-1, 1-3, 3-5, 5-10, 10+.
BANDS = ((0.1, 0.5, "0.1-0.5c"), (0.5, 1.0, "0.5-1c"), (1.0, 3.0, "1-3c"),
         (3.0, 5.0, "3-5c"), (5.0, 10.0, "5-10c"), (10.0, 100.0, "10c+"))


def band_of(cents: float) -> str | None:
    for lo, hi, name in BANDS:
        if lo <= cents < hi:
            return name
    return None


class FlipRule:
    def __init__(self):
        self.hist = {}        # ticker -> list of (t, yes_ask_cents, no_ask_cents), last 6 s only

    def update(self, ticker: str, t: float, yes_ask: float, no_ask: float) -> dict | None:
        h = self.hist.setdefault(ticker, [])
        h.append((t, yes_ask * 100.0, no_ask * 100.0))
        while h and t - h[0][0] > 6.0:
            h.pop(0)
        old = [x for x in h if t - x[0] >= 5.0]
        if not old:
            return {"abstain": True, "reason": "insufficient_history"}
        _, y0, n0 = old[-1]
        dy, dn = yes_ask * 100.0 - y0, no_ask * 100.0 - n0
        if dy >= RISE_C and dn < OPP_MAX_C:
            return {"abstain": False, "away_from": "yes", "rise_c": round(dy, 3), "opp_move_c": round(dn, 3),
                    "band": band_of(yes_ask * 100.0)}
        if dn >= RISE_C and dy < OPP_MAX_C:
            return {"abstain": False, "away_from": "no", "rise_c": round(dn, 3), "opp_move_c": round(dy, 3),
                    "band": band_of(no_ask * 100.0)}
        return None           # no candidate: nothing is recorded (no forced calls)


def record_candidate(ledger: Path, ticker: str, t: float, cand: dict, now: float | None = None) -> list:
    """Record one prospective shadow prediction per horizon. Refused if not recorded promptly after decision time."""
    now = time.time() if now is None else now
    if now - t > MAX_RECORD_LAG_S:
        raise LG.LedgerRefused(f"retrospective record refused: recorded {now - t:.1f} s after decision")
    out = []
    for h in HORIZONS:
        fields = {"market": ticker, "side": cand["away_from"], "decision_t": t, "horizon_s": h,
                  "target": "flip_away_reversal_within_horizon", "model_id": MODEL_ID,
                  "band": cand.get("band"), "rise_c": cand["rise_c"], "opp_move_c": cand["opp_move_c"],
                  "recorded_at": now, "status_note": "shadow_unvalidated"}
        out.append(LG.record_prediction(ledger, fields))
    return out
