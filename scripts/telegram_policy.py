"""THE authoritative Telegram notification policy (owner, 2026-12-02). Every sender must call check() before
sending; anything that fails is NOT sent and is recorded as POLICY_BLOCKED.

Exactly four prediction notifications, exactly three lines each (owner, 2026-12-02 22:00Z):

    FIRST 6 MIN — 2:00 PM          BUY SIGNAL — 2:02 PM          SELL SIGNAL — 2:05 PM        FINAL 5 MIN — 2:10 PM
    🟢 UP | 🔴 DOWN | 🟡 WAIT       🟢 BUY UP @ 30%               SELL UP @ 65%                🔴 DOWN
    Confidence: 85%                SELL UP @ 65% — NEXT 2–5 MIN  TARGET REACHED               Confidence: 92%
(a BUY DOWN is '🔴 BUY DOWN @ 25%' / 'SELL DOWN @ 55% — NEXT 2–5 MIN'; the SELL side must match the BUY side)

Confidence is either a measured/calibrated percentage, 'not calibrated', or 'none' (WAIT). A BUY must carry a
model-produced SELL target; a BUY without one is not allowed. Besides these, only genuine account facts and safety
warnings may be sent (ALLOWED_OTHER kinds). Legacy kinds (combined-AI openings, minute-6 four-line updates,
multi-horizon forecast tables, paper/research notices, flip warnings) are refused by kind AND by text shape.
Stand-alone: no imports beyond the standard library, so every service (8768 alert runner, 8770 sender) can use it.
"""
import re

PREDICTION_KINDS = {"PRED_FIRST6", "PRED_BUY", "PRED_SELL", "PRED_FINAL5"}
# genuine account facts and safety warnings (unchanged behaviour)
ALLOWED_OTHER = {"REAL_FILL", "REAL_CLOSED", "ACCOUNT_SYNC", "REAL_RISK", "REAL_TIME", "REAL_STALE", "MANUAL_EXIT",
                 "MANUAL_RISK", "DATA_STALE", "FEED_FAILURE", "TEST", "WATCHDOG"}
_T = r"(1[0-2]|[1-9]):[0-5]\d (AM|PM)"
_P = r"\d{1,2}(\.\d)?%"
_DIR = r"(🟢 UP|🔴 DOWN|🟡 WAIT)"
FORMATS = {
    "PRED_FIRST6": re.compile(rf"^FIRST 6 MIN — {_T}\n{_DIR}\nConfidence: (\d{{1,3}}%|not calibrated|none)$"),
    "PRED_FINAL5": re.compile(rf"^FINAL 5 MIN — {_T}\n{_DIR}\nConfidence: (\d{{1,3}}%|not calibrated|none)$"),
    "PRED_BUY": re.compile(rf"^BUY SIGNAL — {_T}\n(🟢 BUY UP|🔴 BUY DOWN) @ {_P}\nSELL (UP|DOWN) @ {_P} — NEXT 2–5 MIN$"),
    "PRED_SELL": re.compile(rf"^SELL SIGNAL — {_T}\nSELL (UP|DOWN) @ ({_P}|unavailable)\n"
                            r"(TARGET REACHED|FORECAST DETERIORATED|WINDOW ENDED)$"),
}
DIRECTION = {"UP": "🟢 UP", "DOWN": "🔴 DOWN", "WAIT": "🟡 WAIT"}
# Owner, 2026-12-05: HARD MAXIMUM scalp BUY price 70% (UP and DOWN), no exceptions for confidence or momentum.
# Applies only to new scalp entries (PRED_BUY); SELL, exits, safety warnings and FIRST6/MINUTE-6/FINAL5 are untouched.
SCALP_MAX_BUY = 0.70
SCALP_MIN_BUY = 0.20
SCALP_PREFERRED_MAX_BUY = 0.65
SCALP_HIGH_PRICE_MIN_NET = 0.03
SCALP_VALIDATED_BELOW_MIN = False
# 66-70c BUYs are DELIVERED only when a candidate has independently validated positive after-fee expectancy in that
# band (prospective, market-clustered). A theoretical target net (>= 3c) is necessary but NOT sufficient. None exists.
SCALP_VALIDATED_HIGH_BAND = False


def pct(p):
    """Contract price as the owner's percent: 0.30 -> '30%', 0.305 -> '30.5%'."""
    v = round(p * 100, 1)
    return f"{int(v)}%" if v == int(v) else f"{v}%"


def check(kind, text):
    """(True, None) if this notice may be sent; otherwise (False, reason)."""
    if kind in PREDICTION_KINDS:
        if not isinstance(text, str) or not FORMATS[kind].match(text):
            return False, f"{kind} text does not match the authorised three-line format"
        if kind == "PRED_BUY":
            lines = text.split("\n")
            side = "UP" if lines[1].startswith("🟢 BUY UP") else "DOWN"
            if not lines[2].startswith(f"SELL {side} @ "):
                return False, "the SELL target must be for the same contract side as the BUY"
            buy = float(lines[1].split(" @ ")[1].rstrip("%")) / 100
            if buy > SCALP_MAX_BUY + 1e-9:
                return False, f"BUY price above the owner's {SCALP_MAX_BUY:.0%} hard maximum"
            if buy > SCALP_PREFERRED_MAX_BUY + 1e-9 and not SCALP_VALIDATED_HIGH_BAND:
                return False, "66-70% BUY needs independently validated positive after-fee expectancy"
            if buy < SCALP_MIN_BUY - 1e-9 and not SCALP_VALIDATED_BELOW_MIN:
                return False, "BUY below 20% needs independently validated predictive evidence"
        if kind in ("PRED_FIRST6", "PRED_FINAL5"):
            lines = text.split("\n")
            if lines[1] == DIRECTION["WAIT"] and lines[2] != "Confidence: none":
                return False, "WAIT carries no confidence"
            if lines[1] != DIRECTION["WAIT"] and lines[2] == "Confidence: none":
                return False, "a directional call needs a measured confidence or 'not calibrated'"
        return True, None
    if kind in ALLOWED_OTHER:
        return True, None
    return False, f"kind {kind!r} is not an authorised Telegram notification"


def hm(local_dt):
    """'2:00 PM' from a timezone-aware datetime (no leading zero, no seconds, no zone)."""
    return local_dt.strftime("%I:%M %p").lstrip("0")
