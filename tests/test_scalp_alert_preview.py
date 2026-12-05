"""Shadow alert previews never show an unvalidated probability and default to NO TRADE."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import scalp_alert_preview as ap  # noqa: E402

V = {"status": "SUPPORTED", "p_target": 0.41, "ci": (0.35, 0.47), "n": 260, "net_per_contract": 0.021}


def test_unvalidated_buy_is_no_trade_without_any_probability():
    txt = ap.buy_alert("KXBTC15M-26DEC010015-15", "DOWN", 0.20, 40, 0.35, 0.50, (60, 240), 0.08,
                       "2026-12-01T00:06:30+00:00", {"status": "NOT_CONFIRMED", "p_target": 0.9})
    assert "ACTION: NO TRADE" in txt and "%" not in txt and "BUY" not in txt


def test_validated_buy_shows_executable_ask_and_expiry():
    txt = ap.buy_alert("KXBTC15M-26DEC010015-15", "DOWN", 0.20, 40, 0.35, 0.50, (60, 240), 0.08,
                       "2026-12-01T00:06:30+00:00", V)
    assert "ACTION: BUY DOWN NOW" in txt and "ask: 20¢" in txt and "Signal expiry: 00:06:30 UTC" in txt
    assert "41%" in txt and "+$0.02" in txt


def test_position_alert_separates_estimated_and_actual_pnl():
    txt = ap.position_alert("M", "DOWN", 0.20, 5, 0.17, 30, "HOLD", "setup intact; dip within normal range",
                            0.35, {"status": "PENDING"}, 0.12, 200)
    assert "ESTIMATED P&L before fees: -$0.15" in txt and "NOT VALIDATED" in txt and "ACTUAL" not in txt
    txt = ap.position_alert("M", "DOWN", 0.20, 5, 0.36, 30, "EXIT NOW", "target reached", 0.35, None, 0.12, 100,
                            filled_exit=0.70)
    assert "ACTUAL filled: +$0.70" in txt and "Exit reason: target reached" in txt


def test_final5_forecast_without_edge_says_no_trade():
    txt = ap.final5_alert("M", "UP", 0.84, 62.0, 0.82, 0.84, 0.16, 0.18, "engine UP, distance model UP", 1.2,
                          {"label": "retrospective holdout only"}, net_edge=None)
    assert "Trade: NO TRADE" in txt and "not a buy recommendation" in txt


def test_preview_clock_is_utc_and_partial_depth_has_no_executable_estimate():
    assert ap.hhmmss("2026-11-29T18:30:00-07:00") == "01:30:00 UTC"
    text = ap.position_alert("KXBTC15M-TEST", "DOWN", .50, 3, .52, 1, "WAIT", "insufficient size",
                             None, None, .40, 180)
    assert "Executable bid now: — (1 shown)" in text
    assert "ESTIMATED P&L before fees: —" in text


def test_manual_preview_quotes_net_target_and_stop_instead_of_raw_price_offsets():
    text = ap.position_alert("KXBTC15M-TEST", "DOWN", .50, 3, .52, 4, "HOLD", "setup intact",
                             None, None, None, 180, target_net=.15, risk_net=.30)
    assert "Target net: +$0.15 after modeled fees" in text
    assert "Risk limit: -$0.30 net after modeled fees" in text
