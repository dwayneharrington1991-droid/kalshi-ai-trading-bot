"""The authoritative Telegram policy: exactly four three-line prediction formats + account/safety kinds only."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import telegram_policy as tp  # noqa: E402


def test_owner_examples_pass_exactly():
    for kind, text in (("PRED_FIRST6", "FIRST 6 MIN — 2:00 PM\n🟢 UP\nConfidence: 85%"),
                       ("PRED_BUY", "BUY SIGNAL — 2:02 PM\n🟢 BUY UP @ 30%\nSELL UP @ 65% — NEXT 2–5 MIN"),
                       ("PRED_SELL", "SELL SIGNAL — 2:05 PM\nSELL UP @ 65%\nTARGET REACHED"),
                       ("PRED_FINAL5", "FINAL 5 MIN — 2:10 PM\n🔴 DOWN\nConfidence: 92%"),
                       ("PRED_FIRST6", "FIRST 6 MIN — 10:00 AM\n🟡 WAIT\nConfidence: none"),
                       ("PRED_FINAL5", "FINAL 5 MIN — 12:10 PM\n🟢 UP\nConfidence: not calibrated")):
        assert tp.check(kind, text) == (True, None), text


def test_anything_else_is_refused():
    bad = [("PRED_FINAL5", "FINAL 5 MIN — 2:10 PM · TESTING\n🔴 DOWN\nConfidence: 92%"),        # extra heading text
           ("PRED_FINAL5", "FINAL 5 MIN — 2:10 PM\n🔴 DOWN\nConfidence: 92%\nmore"),           # four lines
           ("PRED_FINAL5", "FINAL 5 MIN — 2:10:01 PM MST\n🔴 DOWN\nConfidence: 92%"),          # seconds / zone
           ("PRED_FIRST6", "FIRST 6 MIN — 2:00 PM\n🟡 WAIT\nConfidence: 60%"),                 # WAIT with confidence
           ("PRED_FIRST6", "FIRST 6 MIN — 2:00 PM\n🟢 UP\nConfidence: none"),                  # call without confidence
           ("PRED_BUY", "BUY SIGNAL — 2:02 PM\nBUY UP @ 30%\nSELL TARGET unavailable"),     # BUY without target
           ("PRED_SELL", "SELL SIGNAL — 2:05 PM\nSELL UP @ 65%\nbecause XEX-TOX said so"),
           ("RESEARCH_FORECAST", "📊 BTC SMART SCALP — FORECAST"), ("FINAL5", "🎯 FINAL 5-MINUTE CALL"),
           ("PAPER_BUY", "x"), ("LEGACY", "COMBINED CALL: UP")]
    for kind, text in bad:
        assert tp.check(kind, text)[0] is False, (kind, text)


def test_buy_sides_must_match():
    assert tp.check("PRED_BUY", "BUY SIGNAL — 3:52 PM\n🔴 BUY DOWN @ 25%\nSELL DOWN @ 55% — NEXT 2–5 MIN")[0]
    assert tp.check("PRED_BUY", "BUY SIGNAL — 3:52 PM\n🔴 BUY DOWN @ 25%\nSELL UP @ 55% — NEXT 2–5 MIN")[0] is False
    assert tp.check("PRED_BUY", "BUY SIGNAL — 3:52 PM\n🟢 BUY UP @ 25%\nSELL DOWN @ 55% — NEXT 2–5 MIN")[0] is False


def test_old_layouts_are_refused():
    for kind, text in (("PRED_FINAL5", "2:10 PM — FINAL 5 MIN\nDOWN\nConfidence: 92%"),        # time first, no emoji
                       ("PRED_BUY", "BUY SIGNAL — 2:02 PM\nBUY UP @ 30¢\nSELL @ 65¢ — NEXT 2–5 MIN")):  # cents
        assert tp.check(kind, text)[0] is False
    assert tp.pct(0.30) == "30%" and tp.pct(0.305) == "30.5%"


def test_account_and_safety_kinds_pass():
    for k in ("REAL_FILL", "REAL_CLOSED", "REAL_RISK", "REAL_TIME", "REAL_STALE", "DATA_STALE", "FEED_FAILURE", "WATCHDOG"):
        assert tp.check(k, "anything")[0] is True
