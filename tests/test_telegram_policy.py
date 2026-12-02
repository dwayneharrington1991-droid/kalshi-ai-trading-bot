"""The authoritative Telegram policy: exactly four three-line prediction formats + account/safety kinds only."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import telegram_policy as tp  # noqa: E402


def test_owner_examples_pass_exactly():
    for kind, text in (("PRED_FIRST6", "2:00 PM — FIRST 6 MIN\nUP\nConfidence: 85%"),
                       ("PRED_BUY", "2:02 PM — BUY SIGNAL\nBUY UP @ 30¢\nSELL @ 65¢ — NEXT 2–5 MIN"),
                       ("PRED_SELL", "2:05 PM — SELL SIGNAL\nSELL UP @ 65¢\nTARGET REACHED"),
                       ("PRED_FINAL5", "2:10 PM — FINAL 5 MIN\nDOWN\nConfidence: 92%"),
                       ("PRED_FIRST6", "10:00 AM — FIRST 6 MIN\nWAIT\nConfidence: none"),
                       ("PRED_FINAL5", "12:10 PM — FINAL 5 MIN\nUP\nConfidence: not calibrated")):
        assert tp.check(kind, text) == (True, None), text


def test_anything_else_is_refused():
    bad = [("PRED_FINAL5", "2:10 PM — FINAL 5 MIN · TESTING\nDOWN\nConfidence: 92%"),        # extra heading text
           ("PRED_FINAL5", "2:10 PM — FINAL 5 MIN\nDOWN\nConfidence: 92%\nmore"),           # four lines
           ("PRED_FINAL5", "2:10:01 PM MST — FINAL 5 MIN\nDOWN\nConfidence: 92%"),          # seconds / zone
           ("PRED_FIRST6", "2:00 PM — FIRST 6 MIN\nWAIT\nConfidence: 60%"),                 # WAIT with confidence
           ("PRED_FIRST6", "2:00 PM — FIRST 6 MIN\nUP\nConfidence: none"),                  # call without confidence
           ("PRED_BUY", "2:02 PM — BUY SIGNAL\nBUY UP @ 30¢\nSELL TARGET unavailable"),     # BUY without target
           ("PRED_SELL", "2:05 PM — SELL SIGNAL\nSELL UP @ 65¢\nbecause XEX-TOX said so"),
           ("RESEARCH_FORECAST", "📊 BTC SMART SCALP — FORECAST"), ("FINAL5", "🎯 FINAL 5-MINUTE CALL"),
           ("PAPER_BUY", "x"), ("LEGACY", "COMBINED CALL: UP")]
    for kind, text in bad:
        assert tp.check(kind, text)[0] is False, (kind, text)


def test_account_and_safety_kinds_pass():
    for k in ("REAL_FILL", "REAL_CLOSED", "REAL_RISK", "REAL_TIME", "REAL_STALE", "DATA_STALE", "FEED_FAILURE", "WATCHDOG"):
        assert tp.check(k, "anything")[0] is True
