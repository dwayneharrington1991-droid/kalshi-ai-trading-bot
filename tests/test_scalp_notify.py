"""Smart Scalp PAPER notification stream: queued by the paper service, delivered by a separate sender.

Covers: labels and required fields, dedup (never queued or delivered twice, incl. restart), expiry (never sent
late as actionable), opening-alert quiet windows, rate limits / per-market caps, at-most-once delivery on sender
failure, HOLD only on state changes, EXIT/CLOSED from confirmed paper fills only, stale-feed notices, rollover.
"""
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import scalp_notify as sn  # noqa: E402
import smart_scalp_service as ss  # noqa: E402
OPEN = 1_800_000_000.0


def quote(ub, ua, size=100):
    return {"ub": ub, "ua": ua, "ubs": size, "uas": size, "db": round(1 - ua, 4), "da": round(1 - ub, 4),
            "dbs": size, "das": size, "up_bid_depth5": size, "down_bid_depth5": size}


def engine(tmp_path):
    e = ss.Engine(ss.Ledger(tmp_path / "l.sqlite3"))
    e.new_market({"ticker": "KXBTC15M-TEST", "opens": OPEN, "closes": OPEN + 900, "strike": 100000.0}, OPEN)
    return e


def feed(e, t0, t1, ub_of, ref_of, step=2.0):
    t = t0
    while t <= t1:
        ub = ub_of(t)
        e.add_row(OPEN + t, quote(ub, round(ub + 0.02, 2)), ref_of(t), OPEN + t - 0.5)
        e.step(OPEN + t)
        t += step


CFG = dict(sn.DEFAULT_CONFIG, enabled=True, kinds=sorted(sn.KIND_PRIORITY))  # policy tests cover every kind


def ob(tmp_path):
    return sn.Outbox(tmp_path / "n.sqlite3")


def rows(o, where="1=1"):
    return o.db.execute(f"SELECT kind, status, dedup_key, text, expires_at, error, latency_s FROM notices "
                        f"WHERE {where} ORDER BY id").fetchall()


def test_queue_is_deduplicated_by_key(tmp_path):
    o = ob(tmp_path)
    assert o.queue(1.0, "PAPER_EXIT", "EXIT|7", "x") is True
    assert o.queue(2.0, "PAPER_EXIT", "EXIT|7", "x again") is False
    assert len(rows(o)) == 1
    # a second Outbox on the same file (service restart) still refuses the duplicate
    assert sn.Outbox(tmp_path / "n.sqlite3").queue(3.0, "PAPER_EXIT", "EXIT|7", "x") is False


def test_buy_message_has_every_required_field_and_labels():
    txt = sn.paper_buy("KXBTC15M-X", "UP", 0.42, 37, 0.41, 12, OPEN + 100, OPEN + 105,
                       [("S2_MOMENTUM_LAG", ("grid", 0.15, 0.20, 240)), ("S1_DV_EDGE_SETTLE", ("settle", None, None, 900))],
                       "PAPER ONLY - no strategy supported")
    for must in ("🟢 PAPER BUY UP — 42¢", "KXBTC15M-X", "Expires in 5s"):
        assert must in txt, must
    assert len(txt.splitlines()) <= 4
    assert "BUY NOW" not in txt


def test_decide_expiry_staleness_and_disabled():
    base = {"kind": "PAPER_BUY", "priority": sn.P_BUY, "ticker": "T", "created_at": 1000.0, "expires_at": 1005.0,
            "market_opens": 1000.0 - 200}
    assert sn.decide(base, 1001.0, CFG, 0, {})[0] == "SEND"
    assert sn.decide(base, 1004.5, CFG, 0, {})[0] == "EXPIRED_NOT_SENT"       # < 1 s of life left
    assert sn.decide(base, 1001.0, dict(CFG, enabled=False), 0, {})[0] == "DISABLED_NOT_SENT"
    hold = dict(base, kind="PAPER_HOLD", priority=sn.P_HOLD, expires_at=None)
    assert sn.decide(hold, 1000 + 61, CFG, 0, {})[0] == "STALE_NOT_SENT"
    closed = dict(hold, kind="PAPER_CLOSED", priority=sn.P_INFO)
    assert sn.decide(closed, 1000 + 61, CFG, 0, {})[0] == "SEND"


def test_quiet_windows_protect_opening_and_minute6_alerts():
    opens = 9000.0
    n = {"kind": "PAPER_CLOSED", "priority": sn.P_INFO, "ticker": "T", "created_at": opens + 5, "expires_at": None,
         "market_opens": opens}
    assert sn.decide(n, opens + 10, CFG, 0, {})[0] == "DEFER"                 # opening alert window
    assert sn.decide(dict(n, created_at=opens + 361), opens + 365, CFG, 0, {})[0] == "DEFER"   # minute-6 window
    assert sn.decide(dict(n, created_at=opens + 395), opens + 395, CFG, 0, {})[0] == "SEND"
    buy = dict(n, kind="PAPER_BUY", priority=sn.P_BUY, created_at=opens + 20, expires_at=opens + 25)
    assert sn.decide(buy, opens + 20.5, CFG, 0, {})[0] == "SUPPRESSED_OPENING_WINDOW"


def test_rate_limits_drop_hold_first_and_cap_low_priority_per_market():
    n = {"kind": "PAPER_HOLD", "priority": sn.P_HOLD, "ticker": "T", "created_at": 1000.0, "expires_at": None,
         "market_opens": 1000.0 - 500}
    assert sn.decide(n, 1001, CFG, CFG["per_minute"], {})[0] == "RATE_LIMITED_NOT_SENT"
    ex = dict(n, kind="PAPER_EXIT", priority=sn.P_EXIT)
    assert sn.decide(ex, 1001, CFG, CFG["per_minute"], {})[0] == "SEND"       # urgent reserve
    assert sn.decide(ex, 1001, CFG, CFG["per_minute"] + 3, {})[0] == "DEFER"   # never dropped, delayed
    buy = dict(n, kind="PAPER_BUY", priority=sn.P_BUY, expires_at=1005.0)
    assert sn.decide(buy, 1001, CFG, 0, {"T": CFG["per_market_low"]})[0] == "RATE_LIMITED_NOT_SENT"


BUYTXT = "BUY SIGNAL — 2:02 PM\n🟢 BUY UP @ 30%\nSELL UP @ 65% — NEXT 2–5 MIN"
SELLTXT = "SELL SIGNAL — 2:05 PM\nSELL UP @ 65%\nTARGET REACHED"


def test_sender_records_latency_and_never_resends(tmp_path):
    o = ob(tmp_path)
    now = OPEN + 200
    o.queue(now, "PRED_BUY", "BUY|1", BUYTXT, ticker="T", expires_at=now + 5, market_opens=OPEN)
    sent = []
    res = sn.sender_pass(o, CFG, {"TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "y"}, now + 0.4,
                         send=lambda c, t: sent.append(t) or "m1")
    assert res and res[0][1] == "SENT" and sent == [BUYTXT]
    (kind, status, _, _, _, err, lat), = rows(o)
    assert status == "SENT" and lat is not None and err is None
    # a second pass (or a restarted sender) sends nothing more
    sn.sender_pass(o, CFG, {"TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "y"}, now + 1, send=lambda c, t: sent.append(t))
    assert sent == [BUYTXT]


def test_failed_or_crashed_send_is_never_retried(tmp_path):
    o = ob(tmp_path)
    now = OPEN + 200
    o.queue(now, "PRED_SELL", "EXIT|1", SELLTXT, ticker="T", market_opens=OPEN)

    def boom(c, t):
        raise sn.TelegramHTTPRejected(429)
    sn.sender_pass(o, CFG, {"TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "y"}, now, send=boom)
    assert rows(o)[0][1] == "FAILED" and "429" in rows(o)[0][5]
    # a row left SENDING by a crash mid-send is not picked up again
    o.queue(now, "PRED_SELL", "EXIT|2", SELLTXT, ticker="T", market_opens=OPEN)
    o.db.execute("UPDATE notices SET status='SENDING' WHERE dedup_key='EXIT|2'")
    calls = []
    sn.sender_pass(o, CFG, {"TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "y"}, now + 1, send=lambda c, t: calls.append(t))
    assert calls == []


def test_expired_buy_is_not_sent(tmp_path):
    o = ob(tmp_path)
    now = OPEN + 200
    o.queue(now, "PAPER_BUY", "BUY|1", "buy", ticker="T", expires_at=now + 5, market_opens=OPEN)
    calls = []
    sn.sender_pass(o, CFG, {"TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "y"}, now + 6, send=lambda c, t: calls.append(t))
    assert calls == [] and rows(o)[0][1] == "EXPIRED_NOT_SENT"


def test_missing_credentials_never_crash_and_are_reported(tmp_path):
    o = ob(tmp_path)
    o.queue(OPEN + 200, "PRED_SELL", "EXIT|1", SELLTXT, ticker="T", market_opens=OPEN)
    sn.sender_pass(o, CFG, None, OPEN + 200.5)
    assert rows(o)[0][1] == "NO_CREDENTIALS"


def test_credentials_require_a_private_file_and_are_never_in_status(tmp_path):
    f = tmp_path / "c.env"
    f.write_text("TELEGRAM_BOT_TOKEN=secret-token\nTELEGRAM_CHAT_ID=42\n")
    if os.name != "nt":                         # POSIX permission bits (Oracle); Windows has no 0600 mode
        f.chmod(0o644)
        assert sn.load_credentials(f) is None
        f.chmod(0o600)
        assert sn.load_credentials(f) == {"TELEGRAM_BOT_TOKEN": "secret-token", "TELEGRAM_CHAT_ID": "42"}
    o = ob(tmp_path)
    sn.HOME = tmp_path
    sn.write_status(o, CFG, {"TELEGRAM_BOT_TOKEN": "secret-token", "TELEGRAM_CHAT_ID": "42"}, OPEN, None)
    s = (tmp_path / "scalp_telegram_status.json").read_text()
    assert "secret-token" not in s and '"42"' not in s and json.loads(s)["credentials"] is True


def test_watchdog_reports_service_down_once_and_recovery(tmp_path):
    o = ob(tmp_path)
    latest = tmp_path / "scalp_latest.json"
    latest.write_text("{}")
    st = {}
    m = latest.stat().st_mtime
    sn.watchdog(o, m + 61, latest, st)
    sn.watchdog(o, m + 90, latest, st)
    assert [r[0] for r in rows(o)] == ["FEED_FAILURE"]
    sn.watchdog(o, m + 5, latest, st)
    assert [r[0] for r in rows(o)] == ["FEED_FAILURE", "DATA_RECOVERED"]


# ------------------------------------------------------------------ engine integration (queue only, never sends)
def eng(tmp_path):
    e = engine(tmp_path)
    e.outbox = ob(tmp_path)
    return e


def test_paper_signal_queues_one_expiring_labelled_buy_per_minute(tmp_path, monkeypatch):
    monkeypatch.setitem(ss.STRATEGIES, "S1_DV_EDGE", dict(ss.STRATEGIES["S1_DV_EDGE"], param=0.05,
                                                         exit=("grid", 0.05, 0.10, 120)))
    e = eng(tmp_path)
    ref = lambda t: 100000 + (t % 20) * 3 + (150 if t >= 200 else 0)
    feed(e, 0, 300, lambda t: 0.48, ref)
    sigs = e.ledger.db.execute("SELECT COUNT(*) FROM events WHERE kind='PAPER_SIGNAL' AND book='S1_DV_EDGE'").fetchone()[0]
    buys = rows(e.outbox, "kind='PAPER_BUY'")
    assert sigs >= 2 and 1 <= len(buys) < sigs
    times = [r[0] for r in e.outbox.db.execute("SELECT created_at FROM notices WHERE kind='PAPER_BUY' ORDER BY id")]
    assert all(b - a >= ss.BUY_NOTICE_MIN_S for a, b in zip(times, times[1:]))     # same side, >= 60 s apart
    first = buys[0]
    created = e.outbox.db.execute("SELECT created_at FROM notices WHERE kind='PAPER_BUY' ORDER BY id").fetchone()[0]
    assert first[4] == pytest.approx(created + ss.SIGNAL_EXPIRY_S)
    assert first[3].startswith("🟢 PAPER BUY ") and "Expires in" in first[3]
    assert e.active_signal and e.active_signal["expires_ts"] - e.active_signal["signal_ts"] == ss.SIGNAL_EXPIRY_S


def test_control_book_never_notifies(tmp_path):
    e = eng(tmp_path)
    feed(e, 0, 400, lambda t: 0.48, lambda t: 100000 + (t % 20) * 3)
    assert all("S0_CONTROL" not in (r[3] or "") for r in rows(e.outbox))
    assert e.ledger.db.execute("SELECT COUNT(*) FROM events WHERE kind='PAPER_FILL' AND book='S0_CONTROL'").fetchone()[0] > 0


def test_exit_and_closed_only_from_confirmed_paper_fills(tmp_path, monkeypatch):
    monkeypatch.setitem(ss.STRATEGIES, "S1_DV_EDGE", dict(ss.STRATEGIES["S1_DV_EDGE"], param=0.05,
                                                         exit=("grid", 0.05, 0.10, 120)))
    e = eng(tmp_path)
    ref = lambda t: 100000 + (t % 20) * 3 + (150 if t >= 200 else 0)
    feed(e, 0, 300, lambda t: 0.48 if t < 240 else 0.70, ref)
    fills = {r[0] for r in e.ledger.db.execute("SELECT id FROM events WHERE kind='PAPER_FILL'")}
    for kind in ("PAPER_EXIT", "PAPER_CLOSED"):
        got = e.outbox.db.execute("SELECT position_id, text FROM notices WHERE kind=?", (kind,)).fetchall()
        assert got, kind
        assert all(pid in fills for pid, _ in got)
        assert all(f"#{pid}" in txt and "PAPER" in txt for pid, txt in got), got
    closed = [r[0] for r in e.outbox.db.execute("SELECT text FROM notices WHERE kind='PAPER_CLOSED'")]
    assert all("NET " in c for c in closed) and any("(WIN)" in c for c in closed)


def test_hold_notices_only_on_state_change_with_minimum_interval(tmp_path):
    e = eng(tmp_path)
    feed(e, 0, 120, lambda t: 0.48, lambda t: 100000 + (t % 20) * 3)
    pid = e.manual_buy({"side": "UP", "price": 0.50, "qty": 1, "risk_limit": 0.30}, OPEN + 120)
    # price wiggles up and down every few seconds for 5 minutes
    feed(e, 122, 420, lambda t: 0.52 if int(t) % 8 < 4 else 0.47, lambda t: 100000 + (t % 20) * 3)
    holds = e.outbox.db.execute("SELECT created_at FROM notices WHERE kind='MANUAL_HOLD' AND position_id=?",
                                (pid,)).fetchall()
    assert 1 <= len(holds) <= 2
    if len(holds) == 2:
        assert holds[1][0] - holds[0][0] >= ss.HOLD_NOTICE_MIN_S
    txt = e.outbox.db.execute("SELECT text FROM notices WHERE kind='MANUAL_HOLD'").fetchone()[0]
    assert txt.startswith("🟡 HOLD UP") and "your typed position" in txt and "Manual decision" in txt


def test_manual_exit_and_risk_warning_are_informational(tmp_path):
    e = eng(tmp_path)
    feed(e, 0, 120, lambda t: 0.48, lambda t: 100000 + (t % 20) * 3)
    e.manual_buy({"side": "UP", "price": 0.50, "qty": 1, "risk_limit": 0.10}, OPEN + 120)
    feed(e, 122, 200, lambda t: 0.50 if t < 150 else (0.46 if t < 170 else 0.30), lambda t: 100000 + (t % 20) * 3)
    got = e.outbox.db.execute("SELECT kind, dedup_key, text FROM notices WHERE book='manual'").fetchall()
    k = [r[0] for r in got]
    assert "MANUAL_RISK" in k and "MANUAL_EXIT" in k
    assert any(r[1].endswith("|risk limit") for r in got if r[0] == "MANUAL_EXIT")
    assert len({r[1] for r in got}) == len(got)          # repeated EXIT NOW ticks never re-queue the same advice
    assert all("your typed position" in r[2] and "Manual decision" in r[2] for r in got)


def test_stale_feed_notice_once_per_outage_then_recovery(tmp_path):
    e = eng(tmp_path)
    feed(e, 0, 100, lambda t: 0.48, lambda t: 100000)
    e.last_ok = OPEN + 100
    for dt in (5, 12, 20, 30):
        e.feed_watch(OPEN + 100 + dt)
    assert [r[0] for r in rows(e.outbox)].count("DATA_STALE") == 1
    e.last_ok = OPEN + 131
    e.feed_watch(OPEN + 132)
    assert [r[0] for r in rows(e.outbox)][-1] == "DATA_RECOVERED"


def test_rollover_and_restart_do_not_duplicate_notices(tmp_path, monkeypatch):
    monkeypatch.setitem(ss.STRATEGIES, "S1_DV_EDGE", dict(ss.STRATEGIES["S1_DV_EDGE"], param=0.05,
                                                         exit=("grid", 0.05, 0.10, 120)))
    e = eng(tmp_path)
    ref = lambda t: 100000 + (t % 20) * 3 + (150 if t >= 200 else 0)
    feed(e, 0, 300, lambda t: 0.48 if t < 240 else 0.70, ref)
    before = rows(e.outbox)
    e2 = ss.Engine(e.ledger)
    e2.outbox = sn.Outbox(tmp_path / "n.sqlite3")
    e2.restore(OPEN + 302)
    e2.market = e.market
    keys = [r[2] for r in before]
    assert keys and all(e2.notify(OPEN + 303, kind, key, "dup") is False for kind, _, key, *_ in before)
    assert len(rows(e2.outbox)) == len(before)
    e2.new_market({"ticker": "KXBTC15M-NEXT", "opens": OPEN + 900, "closes": OPEN + 1800, "strike": 1.0}, OPEN + 900)
    e2.feed_watch(OPEN + 905)                   # no stale notice before the first fresh quote of a new market
    assert not any(r[0] == "DATA_STALE" for r in rows(e2.outbox))


def test_notify_failure_never_breaks_the_paper_loop(tmp_path):
    e = engine(tmp_path)

    class Broken:
        def queue(self, *a, **k):
            raise OSError("disk full")
    e.outbox = Broken()
    feed(e, 0, 200, lambda t: 0.48, lambda t: 100000 + (t % 20) * 3)
    assert e.notify(OPEN + 201, "PAPER_EXIT", "k", "t") is False
    assert any("notice queue unavailable: OSError" in x for x in e.errors)
    assert all("disk full" not in x for x in e.errors)


def test_status_api_carries_server_time_for_skew_free_freshness(tmp_path, monkeypatch):
    import urllib.request
    e = engine(tmp_path)
    e.state = {"generated_at": ss.iso(OPEN), "status": "NO TRADE"}
    monkeypatch.setattr(ss, "PORT", 0)
    srv = ss.serve(e, e.ledger)
    port = srv.server_address[1]
    for path in ("/api/status", "/scalp/api/status"):
        body = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5).read())
        assert body["served_at"] and body["generated_at"] == ss.iso(OPEN)
    srv.shutdown()


def test_page_freshness_uses_server_clock_and_shows_expiry_and_telegram():
    html = (Path(__file__).resolve().parents[1] / "scripts" / "smart_scalp_page.html").read_text(encoding="utf8")
    assert "served_at" in html and "skew" in html                  # iPad clock errors cannot fake staleness
    for el in ('id="sig"', 'id="tg"', 'id="notices"', 'id="openings"', 'id="unreal"', 'id="ovdd"', 'id="stale"'):
        assert el in html, el
    assert "expires in" in html and "EXPIRED" in html and "do not act" in html
    assert "previews and are NOT sent" not in html                 # the banner no longer contradicts delivery
    assert "O.net/O.completed-ctl" in html                          # headline vs-control: current-version rule books
    assert r"location.pathname.replace(/\/+$/,'')==='/scalp'?'/scalp':''" in html   # /scalp, /scalp/ -> /scalp/api/*


def test_sender_never_persists_raw_transport_errors(tmp_path):
    o = ob(tmp_path)
    now = OPEN + 200
    secret = "fixture-auth-token-private"
    o.queue(now, "PRED_SELL", "EXIT|audit", SELLTXT, ticker="T", market_opens=OPEN)

    def send(cred, message):
        raise RuntimeError("transport returned " + cred["TELEGRAM_BOT_TOKEN"])

    sn.sender_pass(o, CFG, {"TELEGRAM_BOT_TOKEN": secret}, now, send=send)
    [(kind, status, _, _, _, error, _)] = rows(o)
    assert status == "FAILED"
    assert secret not in error


def test_queued_position_advice_expires_at_the_market_rollover():
    item = dict(kind="PAPER_EXIT", priority=sn.P_EXIT, ticker="ENDED", created_at=OPEN + 890,
                expires_at=None, market_opens=OPEN)
    assert sn.decide(item, OPEN + 901, CFG, 0, {})[0] == "EXPIRED_NOT_SENT"
    assert sn.decide(dict(item, kind="PAPER_CLOSED"), OPEN + 940, CFG, 0, {})[0] == "SEND"


def test_messages_use_the_owner_short_formats():
    tk = "KXBTC15M-26NOV301730-30"
    assert sn.market_label(tk) == "BTC 15M closes 3:30:00 PM MST"
    close = sn.ticker_close_ts(tk)
    buy = sn.paper_buy(tk, "DOWN", 0.22, 5, 0.21, 9, close - 200, close - 195,
                       [("S1_DV_EDGE", ("thesis", None, 0.2, 240))], "x")
    assert buy == ("🟢 PAPER BUY DOWN — 22¢\nTIME 3:26:40 PM MST · Expires in 5s (3:26:45 PM MST) · "
                   "ELAPSED 11:40 / 15:00 · BTC 15M closes 3:30:00 PM MST")
    v = {"cycle_id": "c", "ticker": tk, "side": "DOWN", "qty": 5.0, "avg_entry": 0.22, "net_est": 0.61,
         "bid": 0.36, "state": "EXIT WATCH", "reason": "target reached", "level": "exit", "seconds_left": 300}
    t = sn.real_position(v).splitlines()
    assert t[0] == "🔴 EXIT WATCH DOWN — 36¢"
    assert t[1] == ("Est. net +$0.61 · you hold 5 @ 22¢ · BTC 15M closes 3:30:00 PM MST · "
                    "Estimated net profit available · Manual decision")
    hard = sn.real_position(dict(v, reason="hard risk limit reached", level="risk", net_est=-0.55, bid=0.12))
    assert hard.startswith("⚠️ RISK LIMIT DOWN — 12¢") and "Experimental" not in hard
    assert sn.real_position(dict(v, state="HOLD", level="hold")).startswith("🟡 HOLD DOWN — 36¢")
    stale = sn.real_position(dict(v, state="DATA STALE", level="stale", net_est=None, bid=None, reason="no fresh quote"))
    assert stale.startswith("⚠️ DATA STALE DOWN — value unknown") and "Value unknown" in stale
    assert sn.final5_short(tk, "UP") == ("🎯 FINAL 5 MIN — UP\nForecast: closes UP · BTC 15M closes 3:30:00 PM MST · "
                                         "Research only")
    assert sn.final5_short(tk, "WAIT").startswith("🎯 FINAL 5 MIN — WAIT\nNo clear call")
    for msg in (buy, sn.real_position(v), sn.final5_short(tk, "DOWN")):
        assert len(msg.splitlines()) == 2 and len(msg) < 170


def test_routine_hold_and_paper_closings_stay_off_telegram_by_default():
    kinds = set(sn.DEFAULT_CONFIG["kinds"])
    # REAL_EXIT (discretionary profit-exit advice) stays dashboard-only until validated and activated by the owner
    assert {"PAPER_HOLD", "PAPER_CLOSED", "REAL_HOLD", "MANUAL_HOLD", "RISK_WARNING", "TIME_WARNING",
            "REAL_EXIT"}.isdisjoint(kinds)
    assert {"PAPER_BUY", "PAPER_EXIT", "FINAL5", "REAL_FILL", "REAL_CLOSED", "REAL_RISK", "REAL_TIME",
            "REAL_STALE", "DATA_STALE", "FEED_FAILURE", "ACCOUNT_SYNC"} <= kinds
    n = {"kind": "PAPER_HOLD", "priority": sn.P_HOLD, "ticker": "T", "created_at": 1000.0, "expires_at": None,
         "market_opens": None}
    assert sn.decide(n, 1000.5, dict(sn.DEFAULT_CONFIG, enabled=True), 0, {})[0] == "KIND_DISABLED_NOT_SENT"


def test_old_market_settlement_is_recorded_without_a_notice(tmp_path):
    e = engine(tmp_path)
    e.outbox = sn.Outbox(tmp_path / "n.sqlite3")
    book = next(iter(ss.SIGNAL_BOOKS))
    old = ss.Position(1, book, "KXBTC15M-OLD", "UP", 0.40, 1.0, 100, OPEN - 4 * 3600, ("settle", None, None, 900))
    fresh = ss.Position(2, book, "KXBTC15M-RECENT", "UP", 0.40, 1.0, 100, OPEN - 600, ("settle", None, None, 900))
    e.positions = {1: old, 2: fresh}
    e.settle_leftovers(OPEN + 60, {"KXBTC15M-OLD": "UP", "KXBTC15M-RECENT": "DOWN"})
    assert e.positions == {}
    assert e.ledger.db.execute("SELECT COUNT(*) FROM events WHERE kind='PAPER_SETTLED'").fetchone()[0] == 2
    got = e.outbox.db.execute("SELECT position_id FROM notices WHERE kind='PAPER_CLOSED'").fetchall()
    assert got == [(2,)]


def test_paper_buy_notice_is_withheld_on_thin_size_and_quote_expiry(tmp_path, monkeypatch):
    e = eng(tmp_path)
    monkeypatch.setattr(e, "fires", lambda book, f, t: book == "S1_DV_EDGE" and t >= 120)
    monkeypatch.setattr(e, "features", lambda *_, **__: {"ask": .50, "bid": .48, "fair": .80, "edge": .30})
    for t in range(0, 120, 2):
        e.add_row(OPEN + t, quote(.48, .50), 100150, OPEN + t)
    e.add_row(OPEN + 120, quote(.48, .50, size=.5), 100150, OPEN + 120)
    assert e.step(OPEN + 120)["status"] != "BUY UP NOW"
    assert not rows(e.outbox, "kind='PAPER_BUY'")
    assert e.active_signal is None
    for t in range(122, 188, 2):
        e.add_row(OPEN + t, quote(.48, .50), 100150, OPEN + t)
    received = OPEN + 188 - ss.sc.MAX_QUOTE_AGE_S + .25
    e.add_row(OPEN + 188, quote(.48, .50), 100150, OPEN + 188, quote_received_at=received)
    e.step(OPEN + 188)
    [buy] = rows(e.outbox, "kind='PAPER_BUY'")
    assert buy[4] == OPEN + 188.25
    assert e.active_signal["expires_ts"] == buy[4]
    assert sn.sender_pass(e.outbox, CFG, {}, OPEN + 188.3, send=lambda *_: pytest.fail("expired"))[0][1] == "EXPIRED_NOT_SENT"


def test_paper_position_never_describes_a_thin_bid_as_executable():
    position = {"id": 12, "ticker": "KXBTC15M-X", "side": "UP", "qty": 3, "entry": .48,
                "exit_policy": ("grid", .05, .10, 240), "book": "S1", "opened_ts": OPEN}
    text = sn.paper_position("PAPER HOLD", position, .50, 1, None, "thin book", 700)
    assert "no bid for full size" in text and "Value unknown" in text
    assert "KXBTC15M-X" in text and "#12" in text
    assert len(text.splitlines()) == 2


def test_reporting_a_manual_sale_invalidates_unsent_position_advice(tmp_path):
    e = eng(tmp_path)
    pid = e.manual_buy({"side": "UP", "price": .48, "qty": 1}, OPEN + 100)
    e.notify(OPEN + 125, "MANUAL_HOLD", "hold-manual", "manual", position_id=pid, book="manual")
    e.notify(OPEN + 125, "PAPER_HOLD", "hold-elsewhere", "paper", position_id=pid + 1, book="S1")
    e.manual_sell({"id": pid, "price": .50}, OPEN + 126)
    assert [r[1] for r in rows(e.outbox)] == ["POSITION_CHANGED_NOT_SENT", "QUEUED"]


def test_sender_rechecks_expiry_after_claim_before_transport(tmp_path):
    o = ob(tmp_path)
    now = OPEN + 200
    o.queue(now, "PRED_BUY", "buy-during-lock", BUYTXT, ticker="T", market_opens=OPEN, expires_at=now + 5)
    ticks = iter([now + 1, now + 5])
    result = sn.sender_pass(o, CFG, {}, now, send=lambda *_: pytest.fail("expired after claim"),
                            clock=lambda: next(ticks))
    assert result[0][1] == "EXPIRED_NOT_SENT"
    assert rows(o)[0][1] == "EXPIRED_NOT_SENT"


def test_paper_quote_text_preserves_fractional_prices_and_sizes():
    msg = sn.paper_buy("KXBTC15M-X", "DOWN", .425, 2.75, .414, 1.25, OPEN, OPEN + 5,
                       [("S1", ("grid", .05, .10, 240))], "fixture")
    assert msg.startswith("🟢 PAPER BUY DOWN — 42.5¢")
def test_old_market_settlement_is_recorded_without_a_notice(tmp_path):
    e = engine(tmp_path)
    e.outbox = sn.Outbox(tmp_path / "n.sqlite3")
    book = next(iter(ss.SIGNAL_BOOKS))
    old = ss.Position(1, book, "KXBTC15M-OLD", "UP", 0.40, 1.0, 100, OPEN - 4 * 3600, ("settle", None, None, 900))
    fresh = ss.Position(2, book, "KXBTC15M-RECENT", "UP", 0.40, 1.0, 100, OPEN - 800, ("settle", None, None, 900))
    e.positions = {1: old, 2: fresh}
    e.settle_leftovers(OPEN + 60, {"KXBTC15M-OLD": "UP", "KXBTC15M-RECENT": "DOWN"})
    assert e.positions == {}
    assert e.ledger.db.execute("SELECT COUNT(*) FROM events WHERE kind='PAPER_SETTLED'").fetchone()[0] == 2
    got = e.outbox.db.execute("SELECT position_id FROM notices WHERE kind='PAPER_CLOSED'").fetchall()
    assert got == [(2,)]


def test_paper_settlement_age_uses_market_close_even_for_late_entry(tmp_path):
    e = eng(tmp_path)
    book = next(iter(ss.SIGNAL_BOOKS))
    pos = ss.Position(1, book, "KXBTC15M-OLD", "UP", .40, 1.0, 840, OPEN + 840,
                      ("settle", None, None, 900))
    e.positions = {1: pos}
    e.settle_leftovers(OPEN + 900 + ss.SETTLE_NOTICE_MAX_S + 1, {pos.ticker: "UP"})
    assert e.ledger.db.execute("SELECT COUNT(*) FROM events WHERE kind='PAPER_SETTLED'").fetchone() == (1,)
    assert not rows(e.outbox, "kind='PAPER_CLOSED'")


def test_horizon_research_message_uses_locked_prices_and_delivers_once(tmp_path):
    from scalp_horizons import HorizonJournal

    e = engine(tmp_path)
    e.horizons = HorizonJournal(tmp_path / "horizons.sqlite3")
    e.outbox = ob(tmp_path)
    for t, bid in [(0, .41), (30, .43), (32, .41), (60, .45)]:
        assert e.add_row(OPEN + t, quote(bid, bid + .02), 100000, OPEN + t)
        e.maybe_horizon_notice(OPEN + t, CFG)
    (message,) = rows(e.outbox, "kind='RESEARCH_FORECAST'")
    assert "2 MIN: UP RISE / DOWN FALL" in message[3]
    assert all(f"{minute} MIN:" in message[3] for minute in [2, 3, 4, 5])
    assert "RESEARCH / UNVALIDATED" in message[3] and "No automatic order" in message[3]
    assert message[4] == OPEN + 35
    e.outbox.queue(OPEN + 30, "REAL_FILL", "FILL|1", "confirmed fill")
    received = []
    ticks = iter([OPEN + 30.5, OPEN + 30.6, OPEN + 30.8, OPEN + 31, OPEN + 31.1, OPEN + 31.25])
    sn.sender_pass(e.outbox, CFG, {"example": True}, OPEN + 30.5, clock=lambda: next(ticks),
                   send=lambda _cred, text: received.append(text) or "mock-msg")
    # owner policy 2026-12-02: the multi-horizon research table is never delivered, even if a config allowed it
    assert received == ["confirmed fill"]
    status = e.outbox.db.execute("SELECT status FROM notices WHERE kind='RESEARCH_FORECAST'").fetchone()[0]
    assert status in ("POLICY_BLOCKED", "KIND_DISABLED_NOT_SENT")


def test_policy_gate_blocks_legacy_kinds_even_when_the_config_allows_them(tmp_path):
    o = ob(tmp_path)
    now = OPEN + 200
    cfg = dict(CFG, kinds=sorted(set(CFG["kinds"]) | {"PAPER_BUY", "FINAL5", "RESEARCH_FORECAST"}))
    o.queue(now, "PAPER_BUY", "L|1", "🟢 PAPER BUY DOWN — 42¢", ticker="T", expires_at=now + 5, market_opens=OPEN)
    o.queue(now, "FINAL5", "L|2", "🎯 FINAL 5-MINUTE CALL\nTime: x\nDirection: UP", ticker="T", market_opens=OPEN)
    o.queue(now, "PRED_FINAL5", "L|3", "FINAL 5 MIN — 2:10 PM\n🔴 DOWN\nConfidence: 92%\nextra line", ticker="T",
            market_opens=OPEN)
    o.queue(now, "PRED_FINAL5", "OK|1", "FINAL 5 MIN — 2:10 PM\n🔴 DOWN\nConfidence: 92%", ticker="T", market_opens=OPEN)
    sent = []
    sn.sender_pass(o, cfg, {"TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "y"}, now + 0.2,
                   send=lambda c, t: sent.append(t) or "m")
    assert sent == ["FINAL 5 MIN — 2:10 PM\n🔴 DOWN\nConfidence: 92%"]
    st = dict(o.db.execute("SELECT dedup_key, status FROM notices").fetchall())
    assert st["L|1"] == st["L|2"] == st["L|3"] == "POLICY_BLOCKED" and st["OK|1"] == "SENT"



def test_research_notice_obeys_stale_and_opening_reserve_even_with_custom_config():
    t = OPEN + 359
    item = dict(kind=sn.RESEARCH_FORECAST, priority=sn.P_HOLD, ticker="T",
                created_at=t, expires_at=t + 5, market_opens=OPEN)
    cfg = dict(CFG, quiet_windows=[])
    assert sn.decide(item, t, cfg, 0, {})[0] == "SUPPRESSED_OPENING_WINDOW"
    assert sn.decide(item, t + 4, cfg, 0, {})[0] == "EXPIRED_NOT_SENT"
    allowed = dict(item, created_at=OPEN + 400, expires_at=OPEN + 405)
    assert sn.decide(allowed, OPEN + 401, cfg, cfg["per_minute"], {})[0] == "RATE_LIMITED_NOT_SENT"
    assert sn.decide(allowed, OPEN + 401, dict(cfg, delivery_mode=sn.LIVE_MODE), 0, {})[0] == "KIND_DISABLED_NOT_SENT"
