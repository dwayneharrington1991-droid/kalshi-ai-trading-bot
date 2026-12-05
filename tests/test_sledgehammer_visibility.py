"""Owner's simplified outputs: three-line TESTING BUY/SELL relay (no engine names, caps, no invented targets) and
the dashboard-only research panel (honest statuses, separate targets, WAIT never scored)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import scalp_notify as sn  # noqa: E402
import scalp_relay  # noqa: E402
import sledgehammer_panel as sp  # noqa: E402


def test_three_line_buy_and_sell_without_invented_target():
    b = sn.testing_buy("UP", 1.8e9, 0.42)
    assert len(b.splitlines()) == 3 and "BUY SIGNAL · TESTING" in b and "BUY UP @ 42¢" in b
    assert "SELL TARGET unavailable" in b and "XEX" not in b and "TOX" not in b and "CHART" not in b
    assert "SELL TARGET @ 55¢" in sn.testing_buy("UP", 1.8e9, 0.42, target=0.55)
    s = sn.testing_sell("UP", 1.8e9, 0.47, "TARGET REACHED")
    assert s.splitlines()[1:] == ["SELL UP @ 47¢", "TARGET REACHED"] and "SELL SIGNAL · TESTING" in s
    assert "unavailable" in sn.testing_sell("UP", 1.8e9, None, "5-MIN WINDOW ENDED")
    assert sn.TESTING_BUY in sn.QUIET_KINDS and sn.KIND_PRIORITY[sn.TESTING_BUY] == sn.P_HOLD   # opt-in, lowest


def test_relay_dedupes_sides_caps_markets_and_only_sells_what_it_bought():
    sent = []
    r = scalp_relay.TestingRelay(lambda ts, kind, key, text, **kw: sent.append((kind, key)) or True, per_market=2)
    tox, chart = r.hook("TOX"), r.hook("CHART")
    tox("BUY", {"ts": 1, "ticker": "M1", "side": "UP", "id": 1, "ask": .4})
    chart("BUY", {"ts": 2, "ticker": "M1", "side": "UP", "id": 9, "ask": .41})        # same side already open
    chart("SELL", {"ts": 3, "ticker": "M1", "side": "UP", "id": 9, "bid": .45})      # never relayed -> no SELL
    tox("SELL", {"ts": 4, "ticker": "M1", "side": "UP", "id": 1, "bid": .45})
    tox("BUY", {"ts": 5, "ticker": "M1", "side": "DOWN", "id": 2, "ask": .5})
    tox("BUY", {"ts": 6, "ticker": "M1", "side": "UP", "id": 3, "ask": .4})           # per-market cap (2) reached
    assert [k for k, _ in sent] == ["TESTING_BUY", "TESTING_SELL", "TESTING_BUY"]


def test_relay_restores_open_positions_and_market_cap_after_restart(tmp_path):
    outbox = sn.Outbox(tmp_path / "notify.sqlite3")
    assert outbox.queue(100, sn.TESTING_BUY, "TB|TOX|1", "buy", ticker="M1")
    outbox.db.execute("UPDATE notices SET status='SENT' WHERE dedup_key='TB|TOX|1'")
    scanner = type("Scanner", (), {
        "BOOK": "TOX",
        "open": [{"ticker": "M1", "side": "UP", "id": 1}],
    })()
    queued = []

    def queue(ts, kind, key, text, **kwargs):
        queued.append((kind, key))
        return outbox.queue(ts, kind, key, text, **kwargs)

    relay = scalp_relay.TestingRelay(queue, per_market=2, outbox=outbox, scanners=(scanner,))
    tox = relay.hook("TOX")
    assert not tox("BUY", {"ts": 101, "ticker": "M1", "side": "UP", "id": 2, "ask": .4})
    assert tox("SELL", {"ts": 102, "ticker": "M1", "side": "UP", "id": 1, "bid": .45})
    assert tox("BUY", {"ts": 103, "ticker": "M1", "side": "DOWN", "id": 3, "ask": .5})
    assert not tox("BUY", {"ts": 104, "ticker": "M1", "side": "UP", "id": 4, "ask": .4})
    assert [kind for kind, _ in queued] == [sn.TESTING_SELL, sn.TESTING_BUY]


def test_relay_does_not_send_orphan_sell_when_buy_was_not_delivered(tmp_path):
    outbox = sn.Outbox(tmp_path / "notify.sqlite3")
    relay = scalp_relay.TestingRelay(
        lambda ts, kind, key, text, **kwargs: outbox.queue(ts, kind, key, text, **kwargs),
        outbox=outbox,
    )
    tox = relay.hook("TOX")
    assert tox("BUY", {"ts": 100, "ticker": "M1", "side": "UP", "id": 1, "ask": .4})
    assert not tox("SELL", {"ts": 405, "ticker": "M1", "side": "UP", "id": 1, "bid": .45})
    assert outbox.db.execute("SELECT kind FROM notices ORDER BY id").fetchall() == [(sn.TESTING_BUY,)]


def test_testing_notice_policy_rejects_missing_or_expired_market_clock():
    n = {"kind": sn.TESTING_BUY, "priority": sn.P_HOLD, "ticker": "M1",
         "created_at": 1001, "expires_at": 1100, "market_opens": None}
    assert sn.decide(n, 1002, sn.DEFAULT_CONFIG | {"enabled": True, "kinds": [sn.TESTING_BUY]}, 0, {})[0] == "STALE_NOT_SENT"
    n["market_opens"] = 900
    assert sn.decide(n, 1002, sn.DEFAULT_CONFIG | {"enabled": True, "kinds": [sn.TESTING_BUY]}, 0, {})[0] == "SEND"
    assert sn.decide(n, 1000, sn.DEFAULT_CONFIG | {"enabled": True, "kinds": [sn.TESTING_BUY]}, 0, {})[0] == "STALE_NOT_SENT"


def test_engine_drops_testing_sell_for_previous_market(tmp_path):
    import smart_scalp_service as ss

    e = ss.Engine(ss.Ledger(tmp_path / "scalp.sqlite3"))
    e.outbox = sn.Outbox(tmp_path / "notify.sqlite3")
    e.new_market({"ticker": "CURRENT", "opens": 1000, "closes": 1900, "strike": 100_000}, 1000)
    assert not e.notify(1050, sn.TESTING_SELL, "TS|TOX|1", "old market",
                        ticker="PREVIOUS")
    assert e.outbox.db.execute("SELECT COUNT(*) FROM notices").fetchone()[0] == 0


def test_panel_is_honest_and_scores_targets_separately():
    tox = {"status": "SCANNING", "p_bid_rise": {"UP": .6, "DOWN": .4}, "call_above": .56, "signals": 10, "closed": 8,
           "scored": 8, "wins": 3, "net_total": -0.4, "open": []}
    chart = {"status": "DATA STALE"}
    p = sp.build("t", tox, chart, None, {}, {"active": False}, None, True)
    e = {r["engine"]: r for r in p["engines"]}
    assert set(e) == {"MASTER", "A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K"}
    assert e["B"]["prediction"] == "BUY UP" and e["A"]["prediction"] == "WAIT" and e["A"]["status"] == "DATA STALE"
    assert e["MASTER"]["prediction"] == "—" and e["C"]["prediction"] == "UNAVAILABLE"
    assert all(r["confidence"] == "not calibrated" for r in p["engines"])
    assert e["H"]["target"] != e["B"]["target"]                                   # settlement vs contract price
    b = p["scoreboard"]["B"]
    assert (b["correct"], b["incorrect"], b["pending"], b["accuracy"]) == (3, 5, 2, 0.375)
    assert b["unscored"] == 0


def test_panel_keeps_unrecoverable_exits_visible_as_unscored():
    tox = {"signals": 5, "closed": 4, "scored": 3, "unscored": 1, "wins": 2, "net_total": -.1}
    board = sp.build("t", tox, {}, None, {}, {}, None, True)["scoreboard"]["B"]
    assert board["correct"] == 2 and board["incorrect"] == 1
    assert board["pending"] == 1 and board["unscored"] == 1
