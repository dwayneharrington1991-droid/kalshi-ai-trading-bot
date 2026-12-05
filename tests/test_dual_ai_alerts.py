"""Dual-AI opening alert: same market only, nothing substituted, one message per ticker, failures recorded."""
import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

spec = importlib.util.spec_from_file_location("dual", Path(__file__).resolve().parents[1] / "scripts" / "dual_ai_alerts.py")
dual = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dual)

OPEN = datetime(2026, 11, 22, 17, 45, tzinfo=timezone.utc)
GEN = OPEN + timedelta(seconds=3)


def _state(ticker="KX-A", up=0.62, gen=GEN):
    return {"prediction_engine": {"initial": {"ticker": ticker, "up": up, "generated_at": gen.isoformat(),
                                              "closes_at": (OPEN + timedelta(minutes=15)).isoformat()}}}


def _ch(ticker="KX-A", live=0.62, up=0.50, status="READY", gen=GEN):
    return {"ticker": ticker, "status": status, "up": up, "live_up": live, "generated_from": gen.isoformat(),
            "closes_at": (OPEN + timedelta(minutes=15)).isoformat()}


class Sender:
    def __init__(self, fail=0):
        self.calls, self.fail = [], fail

    def __call__(self, channel, cfg, text):
        self.calls.append(text)
        if len(self.calls) <= self.fail:
            raise RuntimeError("boom")
        return 200, {"ok": True, "result": {"message_id": 100 + len(self.calls)}}


def test_opening_is_recorded_once_but_the_legacy_message_is_never_sent(tmp_path, monkeypatch):
    """Owner policy 2026-12-02: the combined-AI opening text is retired from Telegram; the frozen calls are still
    recorded immutably (dashboard, scoreboards and accuracy tracking unchanged)."""
    monkeypatch.setattr(dual.time, "sleep", lambda s: None)
    led, s = dual.Ledger(tmp_path / "s.db"), Sender()
    now = OPEN + timedelta(seconds=10)
    assert dual.step(led, s, {}, _state(), _ch(), now, log=lambda x: None) == "POLICY_SUPPRESSED"
    assert dual.step(led, s, {}, _state(), _ch(), now + timedelta(seconds=5), log=lambda x: None) == "DUPLICATE"
    assert s.calls == []
    row = led.db.execute("SELECT ticker, live, combined, text FROM openings").fetchone()
    assert row[0] == "KX-A" and row[1] == "UP" and row[2] == "WAIT" and "COMBINED CALL" in row[3]
    assert led.db.execute("SELECT status FROM deliveries").fetchall() == [("POLICY_SUPPRESSED",)]


def test_opening_records_survive_worker_restart(tmp_path):
    path = tmp_path / "opening.db"
    sender = Sender()
    quiet = lambda _: None
    now = OPEN + timedelta(seconds=10)
    first = dual.Ledger(path)
    assert dual.step(first, sender, {}, _state(), _ch(), now, log=quiet) == "POLICY_SUPPRESSED"
    first.db.close()
    restarted = dual.Ledger(path)
    assert dual.step(restarted, sender, {}, _state(), _ch(), now, log=quiet) == "DUPLICATE"
    assert sender.calls == []


def test_mismatched_market_is_never_paired(tmp_path):
    k, _ = dual.opening(_state(), _ch(ticker="KX-OLD"), OPEN + timedelta(seconds=10))
    assert k == "WAITING"
    k, d = dual.opening(_state(), _ch(live=0.61), OPEN + timedelta(seconds=120))
    assert k == "CHALLENGER_UNAVAILABLE"
    assert "AI #2: WAIT 🟡 — N/A" in dual.message(k, d) and "COMBINED CALL: WAIT 🟡 — N/A" in dual.message(k, d)


def test_no_live_call_or_late_or_stale_record_sends_nothing():
    assert dual.opening({}, _ch(), OPEN)[0] == "SKIP"
    assert dual.opening(_state(), _ch(), OPEN + timedelta(minutes=14, seconds=30))[0] == "SKIP"
    old = OPEN - timedelta(minutes=15) + timedelta(seconds=3)       # previous market's record
    assert dual.opening(_state(gen=old), _ch(gen=old), OPEN + timedelta(seconds=10))[0] == "SKIP"


def test_policy_send_wrapper_refuses_legacy_text_and_allows_the_four_formats():
    s = Sender()
    send = dual.policy_send(s)
    import pytest
    with pytest.raises(dual.PolicyBlocked):
        send("telegram", {}, "KX-A · minute-6 update · expires 18:00 UTC\nCOMBINED CALL: UP")
    send("telegram", {}, "FIRST 6 MIN — 2:00 PM\n🟡 WAIT\nConfidence: none")
    send("telegram", {}, "8768 WATCHDOG\nserver CPU: 95% for 8 runs")                 # safety warning
    assert s.calls == ["FIRST 6 MIN — 2:00 PM\n🟡 WAIT\nConfidence: none", "8768 WATCHDOG\nserver CPU: 95% for 8 runs"]


def _first6_db(tmp_path, rows, outcomes=()):
    import sqlite3
    db = sqlite3.connect(tmp_path / "f.db")
    db.execute("CREATE TABLE first6(ticker TEXT PRIMARY KEY, opens_at TEXT, locked_at TEXT, p_up REAL, direction TEXT, "
               "version TEXT, reference_open REAL)")
    db.execute("CREATE TABLE first6_outcomes(ticker TEXT PRIMARY KEY, opens_at TEXT, reference_open REAL, "
               "reference_6m REAL, outcome TEXT, recorded_at TEXT)")
    db.execute("CREATE TABLE deliveries(id INTEGER PRIMARY KEY, ticker TEXT, at TEXT, status TEXT, message_id INTEGER, error TEXT)")
    db.execute("CREATE TABLE first6_deliveries_log(id INTEGER PRIMARY KEY, ticker TEXT, at TEXT, status TEXT, "
               "message_id INTEGER, error TEXT)")
    db.executemany("INSERT INTO first6 VALUES (?,?,?,?,?,?,?)", rows)
    db.executemany("INSERT INTO first6_outcomes VALUES (?,?,?,?,?,?)", outcomes)
    db.commit()
    return db


def test_first6_notice_three_lines_once_and_never_stale(tmp_path, monkeypatch):
    monkeypatch.setattr(dual.time, "sleep", lambda s: None)
    o = OPEN.isoformat()                                               # 17:45 UTC = 10:45 AM MST
    db = _first6_db(tmp_path, [("KX-A", o, o, 0.45, "WAIT", "v0", 1.0)])
    s = Sender()
    send = dual.policy_send(s)
    assert dual.first6_notify(db, send, {}, OPEN + timedelta(seconds=20), log=lambda x: None) == 1
    assert s.calls == ["FIRST 6 MIN — 10:45 AM\n🟡 WAIT\nConfidence: none"]
    assert dual.first6_notify(db, send, {}, OPEN + timedelta(seconds=30), log=lambda x: None) == 0   # once
    assert db.execute("SELECT status FROM deliveries").fetchall() == [("SENT",)]
    assert db.execute("SELECT status, message_id FROM first6_deliveries WHERE ticker='KX-A'").fetchone() == ("SENT", 101)
    late = OPEN + timedelta(minutes=15)
    db.execute("INSERT INTO first6 VALUES ('KX-B', ?, ?, 0.7, 'UP', 'v0', 1.0)", (late.isoformat(), late.isoformat()))
    assert dual.first6_notify(db, send, {}, late + timedelta(seconds=200), log=lambda x: None) == 0   # stale
    assert len(s.calls) == 1
    assert db.execute("SELECT status FROM first6_deliveries WHERE ticker='KX-B'").fetchone()[0] == "STALE_NOT_SENT"


def test_first6_confidence_is_measured_or_not_calibrated(tmp_path):
    o = OPEN.isoformat()
    rows = [(f"KX-{i}", o, o, 0.72, "UP", "v1", 1.0) for i in range(40)]
    outs = [(f"KX-{i}", o, 1.0, 1.1, "UP" if i < 30 else "DOWN", o) for i in range(40)]
    db = _first6_db(tmp_path, rows, outs)
    assert dual.first6_confidence(db, 0.71, "v1") == "75%"            # 30 of 40 in the 0.70-0.75 bin
    assert dual.first6_confidence(db, 0.90, "v1") == "not calibrated"  # no history in that bin
    assert dual.first6_confidence(db, 0.71, "v2") == "not calibrated"  # other model version


def test_consensus_rule():
    assert dual.combine(0.60, 0.58)[1] == "UP" and dual.combine(0.40, 0.42)[1] == "DOWN"
    assert dual.combine(0.70, 0.54)[1] == "WAIT"          # average 0.62 but challenger did not call UP
    assert dual.combine(0.30, 0.46)[1] == "WAIT"
    assert dual.combine(0.62, 0.40)[1] == "WAIT"
    assert abs(dual.combine(0.62, 0.50)[0] - 0.56) < 1e-12


def test_down_consensus_message_text_is_still_recorded(tmp_path, monkeypatch):
    monkeypatch.setattr(dual.time, "sleep", lambda s: None)
    s, led = Sender(), dual.Ledger(tmp_path / "s.db")
    assert dual.step(led, s, {}, _state(up=0.40), _ch(live=0.40, up=0.30),
                     OPEN + timedelta(seconds=10), log=lambda x: None) == "POLICY_SUPPRESSED"
    text = led.db.execute("SELECT text FROM openings").fetchone()[0]
    assert "COMBINED CALL: DOWN 🔴 — 65%" in text and "AI #2: DOWN 🔴 — 70%" in text and s.calls == []


def test_stored_calls_are_immutable_and_legacy_markets_not_resent(tmp_path, monkeypatch):
    import sqlite3
    import pytest
    monkeypatch.setattr(dual.time, "sleep", lambda s: None)
    path = tmp_path / "s.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE sent(ticker TEXT PRIMARY KEY)")
    old.execute("INSERT INTO sent VALUES ('KX-OLD')")
    old.commit()
    led, s = dual.Ledger(path), Sender()
    now = OPEN + timedelta(seconds=10)
    assert dual.step(led, s, {}, _state(ticker="KX-OLD"), _ch(ticker="KX-OLD"), now, log=lambda x: None) == "DUPLICATE"
    assert dual.step(led, s, {}, _state(), _ch(), now, log=lambda x: None) == "POLICY_SUPPRESSED" and s.calls == []
    with pytest.raises(sqlite3.DatabaseError):
        led.db.execute("UPDATE openings SET combined='UP'")
    with pytest.raises(sqlite3.DatabaseError):
        led.db.execute("DELETE FROM deliveries")


def test_builtin_notifier_steps_aside_only_when_the_service_marker_exists(tmp_path, monkeypatch):
    from src.signals_display import phone_alerts
    monkeypatch.delenv("ALERTS_DISABLED", raising=False)
    marker = tmp_path / "OWNS_OPENING_ALERTS"
    monkeypatch.setattr(phone_alerts, "OWNER_MARKER", marker)
    monkeypatch.setattr(phone_alerts.OpeningAlerts, "__init__", lambda self, *a, **k: None)
    assert phone_alerts.from_journal(tmp_path / "j.db") is not None
    marker.write_text("three-line service")
    assert phone_alerts.from_journal(tmp_path / "j.db") is None


def test_market_history_follows_the_api_cursor():
    pages = {"/api/market-history": {"markets": [{"ticker": "A"}], "pagination": {"has_more": True,
             "next_before_close": "2026-11-22T18:45:00+00:00", "next_before_ticker": "A"}}}
    seen = []

    def fetch(path):
        seen.append(path)
        return pages.get(path, {"markets": [{"ticker": "B"}], "pagination": {"has_more": False}})
    out = dual.market_history(pages=3, fetch=fetch)
    assert [m["ticker"] for m in out["markets"]] == ["A", "B"] and "before_close=2026-11-22T18%3A45%3A00%2B00%3A00" in seen[1]


def test_official_history_maps_kalshi_settlements_and_rejects_unsettled_or_malformed():
    seen = []
    raw = {"markets": [
        {"ticker": "KXBTC15M-26DEC021600-00", "status": "finalized", "result": "no",
         "open_time": "2026-12-02T20:45:00Z", "close_time": "2026-12-02T21:00:00Z"},
        {"ticker": "KXBTC15M-26DEC021615-15", "status": "settled", "result": "yes",
         "open_time": "2026-12-02T21:00:00Z", "close_time": "2026-12-02T21:15:00Z"},
        {"ticker": "KXBTC15M-26DEC021630-30", "status": "closed", "result": "",
         "open_time": "2026-12-02T21:15:00Z", "close_time": "2026-12-02T21:30:00Z"},
        {"ticker": "KXBTC15M-BAD", "status": "finalized", "result": "yes",
         "open_time": "2026-12-02T21:15:00Z", "close_time": "2026-12-02T22:30:00Z"},
        {"ticker": "KXBTC15M-NOTIME", "status": "finalized", "result": "yes"}]}

    def fetch(url):
        seen.append(url)
        return raw
    out = dual.official_history(pages=3, fetch=fetch)["markets"]
    assert [(m["ticker"], m["final_outcome"]) for m in out] == [
        ("KXBTC15M-26DEC021600-00", "DOWN"), ("KXBTC15M-26DEC021615-15", "UP")]
    assert all(m["outcome_status"] == "VERIFIED_OFFICIAL" and m["opening_at"].startswith("2026-12-02T2") for m in out)
    assert "series_ticker=KXBTC15M" in seen[0] and "status=settled" in seen[0] and "limit=300" in seen[0]


def test_outcome_history_prefers_kalshi_and_falls_back_to_the_server_page():
    k = {"markets": [{"ticker": "K"}]}
    assert dual.outcome_history(official=lambda pages: k, fallback=lambda pages: 1 / 0) is k

    def down(pages):
        raise OSError("unreachable")
    assert dual.outcome_history(official=down, fallback=lambda pages: {"markets": ["S"]}) == {"markets": ["S"]}
    assert dual.outcome_history(official=lambda pages: {"markets": []},
                                fallback=lambda pages: {"markets": ["S"]}) == {"markets": ["S"]}


def test_official_history_rows_are_recorded_by_the_scoreboard(tmp_path):
    import sqlite3
    import scoreboard7
    db = sqlite3.connect(tmp_path / "s.db")
    scoreboard7.ensure_tables(db)
    rows = dual.official_history(fetch=lambda url: {"markets": [
        {"ticker": "KXBTC15M-26DEC021600-00", "status": "finalized", "result": "no",
         "open_time": "2026-12-02T20:45:00Z", "close_time": "2026-12-02T21:00:00Z"}]})["markets"]
    assert scoreboard7.record_outcomes(db, rows) == 1
    assert db.execute("SELECT ticker, outcome FROM outcomes7").fetchall() == [("KXBTC15M-26DEC021600-00", "DOWN")]
