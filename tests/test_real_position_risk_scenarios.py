"""End-to-end real-position risk alerts: simulated confirmed positions + mocked quotes -> engine assessment ->
outbox -> delivery policy -> (fake) Telegram, with the production routing (scalp/telegram.json kinds on Oracle).
Nothing here sends a message or touches an account."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_scalp_account as t  # noqa: E402  (shared fixtures: engine_at, cyc, account_file, quote)
from test_scalp_account import OPEN, TK, ss, sn  # noqa: E402

PROD_KINDS = ["ACCOUNT_SYNC", "DATA_STALE", "FEED_FAILURE", "FINAL5", "MANUAL_EXIT", "MANUAL_RISK", "REAL_CLOSED",
              "REAL_FILL", "REAL_RISK", "REAL_STALE", "REAL_TIME", "RESEARCH_FORECAST", "TEST"]
CFG = dict(sn.DEFAULT_CONFIG, enabled=True, kinds=PROD_KINDS)


class Phone:
    def __init__(self):
        self.msgs = []

    def __call__(self, cred, text, **kw):
        self.msgs.append(text)
        return len(self.msgs)


def deliver(e, ts, phone):
    sn.sender_pass(e.outbox, CFG, {"TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "y"}, ts, send=phone,
                   clock=lambda: ts + 0.5)


def step(e, home, ts, open_, phone, ub=None, health_ts=None):
    if ub is not None:
        e.add_row(ts, t.quote(ub, round(ub + 0.02, 2)), 100000, ts - 0.5)
    t.account_file(home, ts, open_, health_ts=health_ts)
    view = e.real_positions(ts, home=home)
    deliver(e, ts, phone)
    return view


def heads(phone):
    return [m.splitlines()[0] for m in phone.msgs]


def test_rapid_decline_warns_once_near_the_limit_then_once_at_the_limit(tmp_path):
    e, phone = t.engine_at(tmp_path, 300, ub=0.40), Phone()
    c = t.cyc(qty=5, avg=0.40, fees=0.09)           # risk limit -10c/contract net = -$0.50 for 5 contracts
    step(e, tmp_path, OPEN + 302, [c], phone, ub=0.40)
    assert phone.msgs == []                          # within limits: HOLD stays on the dashboard
    v = step(e, tmp_path, OPEN + 304, [c], phone, ub=0.34)["positions"][0]
    assert v["state"] == "RISK LIMIT APPROACHING" and -0.50 < v["net_est"] <= -0.40
    assert v["net_est"] == round(5 * (0.34 - 0.40) - 0.09 - ss.sc.fee(0.34, 5), 4)    # entry AND exit fees
    for k in range(3):                               # repeated evaluations never repeat the alert
        step(e, tmp_path, OPEN + 306 + 2 * k, [c], phone, ub=0.34)
    v = step(e, tmp_path, OPEN + 314, [c], phone, ub=0.30)["positions"][0]
    assert v["state"] == "EXIT WATCH" and v["level"] == "risk" and v["net_est"] <= -0.50
    step(e, tmp_path, OPEN + 316, [c], phone, ub=0.29)
    assert heads(phone) == ["⚠️ NEAR RISK LIMIT UP — 34¢", "⚠️ RISK LIMIT UP — 30¢"]
    assert all("MST" in m and "Est. net -$" in m and "you hold 5 @ 40¢" in m for m in phone.msgs)


def test_partial_sale_rearms_the_warning_for_the_remaining_quantity_and_closure_stops_alerts(tmp_path):
    e, phone = t.engine_at(tmp_path, 300, ub=0.40), Phone()
    step(e, tmp_path, OPEN + 302, [t.cyc(qty=5, avg=0.40, fees=0.09)], phone, ub=0.30)
    assert heads(phone) == ["⚠️ RISK LIMIT UP — 30¢"]
    step(e, tmp_path, OPEN + 304, [t.cyc(qty=3, avg=0.40, fees=0.054)], phone, ub=0.30)    # sold 2, 3 left
    assert heads(phone)[-1] == "⚠️ RISK LIMIT UP — 30¢" and "you hold 3 @ 40¢" in phone.msgs[-1]
    n = len(phone.msgs)
    for k in range(5):                                # position closed: no more risk warnings
        step(e, tmp_path, OPEN + 306 + 2 * k, [], phone, ub=0.20)
    assert len(phone.msgs) == n


def test_closing_soon_sends_time_warnings_with_the_actual_net(tmp_path):
    e, phone = t.engine_at(tmp_path, 808, ub=0.70), Phone()
    c = t.cyc(qty=4, avg=0.70, fees=0.06)
    step(e, tmp_path, OPEN + 812, [c], phone, ub=0.71)              # 88 s left
    step(e, tmp_path, OPEN + 814, [c], phone, ub=0.71)
    step(e, tmp_path, OPEN + 872, [c], phone, ub=0.71)              # 28 s left
    assert heads(phone) == ["⏱️ MARKET CLOSING SOON", "⏱️ MARKET CLOSING SOON"]
    assert "TIME REMAINING: 88 SECONDS" in phone.msgs[0] and "TIME REMAINING: 28 SECONDS" in phone.msgs[1]
    assert "CURRENT BID: 71¢ · ESTIMATED NET P&L: -$" in phone.msgs[1]


def test_stale_quote_and_stale_account_never_report_a_price(tmp_path):
    e, phone = t.engine_at(tmp_path, 300, ub=0.40), Phone()
    c = t.cyc(qty=5, avg=0.40, fees=0.09)
    step(e, tmp_path, OPEN + 296, [c], phone)                          # fresh first evaluation (start-up grace)
    v = step(e, tmp_path, OPEN + 330, [c], phone)["positions"][0]      # last quote 30 s old
    assert v["state"] == "DATA STALE" and v["bid"] is None and v["net_est"] is None
    step(e, tmp_path, OPEN + 332, [c], phone)                          # same stale episode: no repeat
    assert heads(phone) == ["⚠️ DATA STALE UP — value unknown"] and "Value unknown" in phone.msgs[0]
    # account service heartbeat lost while a position is held: dashboard DATA STALE at once, ONE Telegram notice
    # once the outage persists 15 s, ONE recovery notice after 10 s healthy (never one per position per flip)
    e2, phone2 = t.engine_at(tmp_path / "b", 300) if (tmp_path / "b").mkdir() is None else (None, None), Phone()
    for k in range(12):                                             # 24 s of lost heartbeat
        v = step(e2, tmp_path / "b", OPEN + 302 + 2 * k, [c], phone2, ub=0.40, health_ts=OPEN + 250)["positions"][0]
        assert v["state"] == "DATA STALE" and v["net_est"] is None
    assert heads(phone2) == ["⚠️ ACCOUNT SYNC DOWN"]
    for k in range(10):                                             # 20 s healthy again
        step(e2, tmp_path / "b", OPEN + 330 + 2 * k, [c], phone2, ub=0.40)
    assert heads(phone2) == ["⚠️ ACCOUNT SYNC DOWN", "✅ ACCOUNT SYNC RECOVERED"]


def test_live_market_mismatch_warns_but_historical_mismatch_stays_on_the_dashboard(tmp_path):
    e, phone = t.engine_at(tmp_path, 300), Phone()
    live = t.cyc(recon="MISMATCH (account 2 vs fills 5)")
    old = dict(live, ticker="KXBTC15M-26NOV291530-30", cycle_id="old", market_closes_at=OPEN - 86400)
    step(e, tmp_path, OPEN + 302, [old, live], phone, ub=0.40)
    step(e, tmp_path, OPEN + 304, [old, live], phone, ub=0.40)
    assert heads(phone) == ["⚠️ CHECK POSITION UP"]


def test_profit_target_advice_stays_off_telegram(tmp_path):
    e, phone = t.engine_at(tmp_path, 300, ub=0.40), Phone()
    v = step(e, tmp_path, OPEN + 302, [t.cyc(qty=5, avg=0.40, fees=0.09)], phone, ub=0.55)["positions"][0]
    assert v["state"] == "EXIT WATCH" and v["level"] == "exit"
    assert phone.msgs == []                           # REAL_EXIT: research, dashboard only until approved


def test_risk_breach_inside_an_opening_quiet_window_is_delivered_immediately_once(tmp_path):
    """A real-position risk breach at 6:04 (inside the minute-6 quiet window) used to be held, expire and be lost
    for good. Safety alerts now bypass the window (separate sender; opening alerts are not delayed)."""
    e, phone = t.engine_at(tmp_path, 362, ub=0.40), Phone()
    c = t.cyc(qty=5, avg=0.40, fees=0.09)
    step(e, tmp_path, OPEN + 364, [c], phone, ub=0.30)               # breach at 6:04
    assert heads(phone) == ["⚠️ RISK LIMIT UP — 30¢"]
    for k in range(20):
        step(e, tmp_path, OPEN + 366 + 2 * k, [c], phone, ub=0.30)   # breach persists: never repeated
    assert len(phone.msgs) == 1


def test_non_safety_notices_still_respect_the_opening_quiet_windows():
    for kind in ("FINAL5", "RESEARCH_FORECAST", "REAL_FILL", "PAPER_BUY"):
        n = {"kind": kind, "priority": sn.KIND_PRIORITY[kind], "ticker": TK, "created_at": OPEN + 362,
             "expires_at": OPEN + 400, "market_opens": OPEN}
        assert sn.decide(n, OPEN + 362.5, dict(sn.DEFAULT_CONFIG, enabled=True, kinds=list(sn.KIND_PRIORITY)),
                         0, {})[0] in ("DEFER", "SUPPRESSED_OPENING_WINDOW"), kind
    for kind in sorted(sn.SAFETY_KINDS):
        n = {"kind": kind, "priority": sn.KIND_PRIORITY[kind], "ticker": TK, "created_at": OPEN + 362,
             "expires_at": OPEN + 372, "market_opens": OPEN}
        assert sn.decide(n, OPEN + 362.5, CFG, 0, {})[0] == "SEND", kind


def test_flickering_bid_size_sends_one_stale_warning_not_a_flood(tmp_path):
    """Production 2026-12-02: the bid for a 17.61-contract position kept dropping below full size and back, and each
    flip sent a new DATA STALE alert (7 in ~3.5 min). Now: one per stale episode, re-armed only after 2 minutes of
    continuous valid pricing, and at most one per position per 5 minutes."""
    e, phone = t.engine_at(tmp_path, 120, ub=0.40), Phone()
    c = t.cyc(qty=10, avg=0.40, fees=0.10)
    for k in range(120):                                     # 4 minutes, bid size alternating 5 / 100 every 2 s
        ts = OPEN + 122 + 2 * k
        e.add_row(ts, t.quote(0.40, 0.42, size=5 if k % 2 else 100), 100000, ts - 0.5)
        step(e, tmp_path, ts, [c], phone)
    assert heads(phone) == ["⚠️ NO FULL-SIZE BID UP"]          # liquidity, not stale data
    for k in range(90):                                      # 3 minutes continuously priced, then stale again
        ts = OPEN + 362 + 2 * k
        step(e, tmp_path, ts, [c], phone, ub=0.40)
    e.add_row(OPEN + 544, t.quote(0.40, 0.42, size=5), 100000, OPEN + 543.5)
    step(e, tmp_path, OPEN + 544, [c], phone)
    assert heads(phone) == ["⚠️ NO FULL-SIZE BID UP"] * 2     # a genuine new episode after >5 min


def test_closing_warning_is_sent_even_with_no_full_size_bid_or_an_earlier_risk_alert(tmp_path):
    """Production 2026-12-02 7:25-7:30 PM MST: a losing position got RISK LIMIT, then NO FULL-SIZE BID, then settled
    at 0 with no closing-time warning. Closing warnings are now independent of other states."""
    e, phone = t.engine_at(tmp_path, 700, ub=0.40), Phone()
    c = t.cyc(qty=5, avg=0.50, fees=0.10)
    step(e, tmp_path, OPEN + 702, [c], phone, ub=0.38)                      # risk limit reached
    assert heads(phone) == ["⚠️ RISK LIMIT UP — 38¢"]
    e.add_row(OPEN + 812, t.quote(0.37, 0.39, size=2), 100000, OPEN + 811.5)  # bid too small for 5
    step(e, tmp_path, OPEN + 812, [c], phone)                               # 88 s left, no full-size bid
    e.add_row(OPEN + 874, t.quote(0.36, 0.38, size=2), 100000, OPEN + 873.5)
    step(e, tmp_path, OPEN + 874, [c], phone)                               # 26 s left
    closing = [m for m in phone.msgs if m.startswith("⏱️ MARKET CLOSING SOON")]
    assert len(closing) == 2 and all("CURRENT EXECUTABLE VALUE UNKNOWN" in m for m in closing)
    for k in range(5):
        step(e, tmp_path, OPEN + 876 + 2 * k, [c], phone)
    assert len([m for m in phone.msgs if m.startswith("⏱️")]) == 2          # never repeated


def test_restart_with_an_open_position_does_not_send_a_false_stale_alert(tmp_path):
    """Production 2026-12-02 14:51:05: a release restart with an open position sent DATA STALE before the first
    fresh quote arrived. A 30 s start-up grace now covers that; a genuine stale quote later is still reported."""
    e, phone = t.engine_at(tmp_path, 300, ub=0.40), Phone()
    c = t.cyc(qty=5, avg=0.40, fees=0.09)
    step(e, tmp_path, OPEN + 330, [c], phone)                  # first evaluation after start, quote 30 s old
    step(e, tmp_path, OPEN + 340, [c], phone)
    assert phone.msgs == []
    step(e, tmp_path, OPEN + 362, [c], phone)                  # still stale beyond the grace: genuine
    assert heads(phone) == ["⚠️ DATA STALE UP — value unknown"]
