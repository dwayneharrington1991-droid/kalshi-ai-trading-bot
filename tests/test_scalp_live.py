"""Public quote and mocked Telegram replay for the isolated experimental alert path."""
import json

from tests.test_scalp_notify import sn, ss, OPEN, eng, quote, rows


import pytest

LIVE = dict(sn.DEFAULT_CONFIG, enabled=True, delivery_mode=sn.LIVE_MODE)
_REAL_POLICY_CHECK = sn.telegram_policy.check


@pytest.fixture(autouse=True)
def _legacy_live_machinery_only(monkeypatch):
    """These tests cover the retired live-experimental state machine; its legacy texts are refused in production
    by telegram_policy (see test_live_kinds_are_refused_by_the_authoritative_policy)."""
    monkeypatch.setattr(sn.telegram_policy, "check", lambda kind, text: (True, None))


def test_live_kinds_are_refused_by_the_authoritative_policy():
    for kind, text in (("LIVE_BUY", "🟢 BUY DOWN — 52¢"), ("LIVE_SELL", "🔴 SELL DOWN"), ("LIVE_FINAL5", "🎯 FINAL 5 MIN — UP")):
        assert _REAL_POLICY_CHECK(kind, text)[0] is False


def tick(engine, t, ub=.48, ua=.50, size=100, *, receipt=None, btc_age=0):
    ts = OPEN + t
    engine.add_row(ts, quote(ub, ua, size), 100_050, ts - btc_age,
                   quote_received_at=None if receipt is None else OPEN + receipt)
    return engine.step(ts)


def select(engine, monkeypatch, directions):
    engine.live_enabled = True
    monkeypatch.setattr(engine, "features", lambda _t, side, **_: {
        "ask": engine.rows[-1][ss.sc.SIDES[side][0]],
        "bid": engine.rows[-1][ss.sc.SIDES[side][2]],
        "fair": .9 if side in directions else .1,
        "edge": .25 if side in directions else -.25,
    })
    monkeypatch.setattr(engine, "fires", lambda book, f, _t: book == "S1_DV_EDGE" and f["edge"] > .1)


def dispatch(engine, t, delivered):
    return sn.sender_pass(engine.outbox, LIVE, {}, OPEN + t,
                          send=lambda _, message: delivered.append(message) or "mock-id",
                          clock=lambda: OPEN + t)


def test_alternating_buy_exit_sequence_has_only_one_position_and_one_exit(tmp_path, monkeypatch):
    e = eng(tmp_path)
    directions = {"DOWN"}
    select(e, monkeypatch, directions)
    delivered = []
    tick(e, 100)
    dispatch(e, 101, delivered)
    assert delivered[0].startswith("🟢 BUY DOWN — 52¢")
    directions.clear()
    directions.add("UP")
    # The quote was observed before the 3 s reaction time that starts at acknowledgement.
    tick(e, 103.5)
    assert e.live_scalp.scenarios["DOWN"]["state"] == "ENTRY WINDOW"
    tick(e, 104)
    assert e.live_scalp.scenarios["DOWN"]["state"] == "HYPOTHETICAL ENTRY"
    # No exit at a high bid with insufficient displayed size, and no reversed BUY.
    tick(e, 108, ub=.27, ua=.28, size=.75)
    assert len(rows(e.outbox)) == 1
    tick(e, 110, ub=.23, ua=.24)
    tick(e, 112, ub=.22, ua=.23)
    assert len(rows(e.outbox)) == 1
    tick(e, 113, ub=.22, ua=.23)
    dispatch(e, 114, delivered)
    assert delivered[1].startswith("🔴 SELL DOWN — 77¢")
    assert "Hypothetical exit" in delivered[1]
    assert all(len(message.splitlines()) == 2 and "EXP" in message for message in delivered)
    entry = e.live_scalp.scenarios["DOWN"]
    assert entry["modeled_net"] == ss.sc.exit_net(.77, .52, 1.0)
    directions.add("DOWN")
    tick(e, 180, ub=.22, ua=.23)
    restarted = ss.Engine(e.ledger)
    restarted.outbox = e.outbox
    restarted.new_market(e.market, OPEN + 181)
    select(restarted, monkeypatch, {"UP"})
    tick(restarted, 190)
    assert [r[0] for r in rows(e.outbox)] == ["LIVE_BUY", "LIVE_SELL"]
    assert restarted.live_scalp.scenarios["DOWN"]["notice_key"] == entry["notice_key"]
    restarted.new_market(dict(e.market, ticker="KXBTC15M-NEXT", opens=OPEN + 900, closes=OPEN + 1800), OPEN + 900)
    assert restarted.live_scalp.scenarios == {}


def test_stale_thin_and_conflicting_inputs_do_not_send_buy(tmp_path, monkeypatch):
    e = eng(tmp_path)
    directions = {"UP", "DOWN"}
    select(e, monkeypatch, directions)
    tick(e, 100)
    directions.remove("DOWN")
    tick(e, 110, btc_age=10)
    tick(e, 120, receipt=116)
    tick(e, 125, size=.5)
    assert not rows(e.outbox)
    assert e.live_scalp.scenarios == {}


def test_no_sell_without_on_time_buy_and_a_post_delivery_quote(tmp_path, monkeypatch):
    e = eng(tmp_path)
    select(e, monkeypatch, {"UP"})
    tick(e, 100)
    # Delivery never occurred. A better quote cannot be used as a modeled entry.
    tick(e, 104, ub=.70, ua=.71)
    tick(e, 105, ub=.70, ua=.71)
    tick(e, 150, ub=.80, ua=.81)
    assert e.live_scalp.scenarios["UP"]["state"] == "EXPIRED"
    assert [r[0] for r in rows(e.outbox)] == ["LIVE_BUY"]


def test_weak_exit_bid_after_delay_withholds_profit_notice(tmp_path, monkeypatch):
    e = eng(tmp_path)
    select(e, monkeypatch, {"UP"})
    tick(e, 100)
    dispatch(e, 100.5, [])
    tick(e, 104)
    tick(e, 110, ub=.68, ua=.69)
    tick(e, 113, ub=.52, ua=.53)
    assert not rows(e.outbox, "kind='LIVE_SELL'")
    assert e.live_scalp.scenarios["UP"]["exit_trigger_at"] is None


def test_final_five_wait_once_with_missing_cutoff_data_and_no_late_direction(tmp_path, monkeypatch):
    e = eng(tmp_path)
    select(e, monkeypatch, set())
    tick(e, 599, ub=.75, ua=.76)
    tick(e, 602, ub=.75, ua=.76, receipt=599)
    assert e.live_final5 is None
    e.maybe_live_final5(OPEN + 605)
    tick(e, 606, ub=.86, ua=.88)
    assert e.live_final5 == "WAIT"
    assert e.ledger.db.execute("SELECT forecast, p_up_kalshi FROM final5").fetchall() == [("WAIT", None)]
    payload = json.loads(e.ledger.db.execute("SELECT detail FROM final5").fetchone()[0])
    assert payload["unavailable_at_cutoff"] is True
    assert [r[0] for r in rows(e.outbox)] == ["LIVE_FINAL5"]
    assert rows(e.outbox)[0][3].startswith("🎯 FINAL 5 MIN — WAIT")


def test_final_five_directional_and_tracker_restart_do_not_duplicate(tmp_path, monkeypatch):
    e = eng(tmp_path)
    select(e, monkeypatch, set())
    tick(e, 600, ub=.75, ua=.76)
    assert e.live_final5 == "UP"
    restarted = ss.Engine(e.ledger)
    restarted.outbox = e.outbox
    restarted.new_market(e.market, OPEN + 601)
    select(restarted, monkeypatch, set())
    tick(restarted, 603, ub=.10, ua=.12)
    assert restarted.live_final5 == "UP"
    delivered = []
    dispatch(restarted, 603, delivered)
    dispatch(restarted, 604, delivered)
    assert len(delivered) == 1 and delivered[0].startswith("🎯 FINAL 5 MIN — UP")


def test_live_sender_filters_out_legacy_alerts_and_keeps_opening_quiet_window(tmp_path):
    outbox = sn.Outbox(tmp_path / "outbox")
    for kind in ("PAPER_BUY", "REAL_FILL", "REAL_HOLD", "PAPER_CLOSED", "LIVE_BUY"):
        outbox.queue(OPEN + 360, kind, kind, kind, market_opens=OPEN, ticker="T", expires_at=OPEN + 365)
    sn.sender_pass(outbox, LIVE, {}, OPEN + 360, send=lambda *_: None)
    statuses = {r[0]: r[1] for r in rows(outbox)}
    assert statuses["LIVE_BUY"] == "SUPPRESSED_OPENING_WINDOW"
    assert all(statuses[kind] == "KIND_DISABLED_NOT_SENT" for kind in statuses if kind != "LIVE_BUY")


def test_late_restart_cannot_send_a_final_five_alert_after_its_delivery_window(tmp_path, monkeypatch):
    engine = eng(tmp_path)
    select(engine, monkeypatch, set())
    tick(engine, 640, ub=.85, ua=.86)
    assert engine.live_final5 == "WAIT"
    assert not rows(engine.outbox)


def test_market_move_cannot_trigger_exit_from_an_expired_buy_ack(tmp_path, monkeypatch):
    engine = eng(tmp_path)
    select(engine, monkeypatch, {"UP"})
    tick(engine, 100)
    engine.outbox.db.execute("UPDATE notices SET status='SENT', sent_at=? WHERE kind='LIVE_BUY'", (OPEN + 106,))
    tick(engine, 104)
    tick(engine, 110, ub=.70, ua=.72)
    assert engine.outbox.buy_delivered_at(engine.live_scalp.scenarios["UP"]["notice_key"]) is None
    assert [r[0] for r in rows(engine.outbox)] == ["LIVE_BUY"]


def test_buy_requires_three_seconds_of_delivery_lifetime(tmp_path, monkeypatch):
    engine = eng(tmp_path)
    select(engine, monkeypatch, {"UP"})
    tick(engine, 100)
    attempted = []
    dispatch(engine, 102, attempted)
    assert not attempted
    assert rows(engine.outbox)[0][1] == "EXPIRED_NOT_SENT"
    assert engine.live_scalp.view(OPEN + 900) == {}
