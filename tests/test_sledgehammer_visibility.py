"""Owner's simplified outputs: three-line TESTING BUY/SELL relay (no engine names, caps, no invented targets) and
the dashboard-only research panel (honest statuses, separate targets, WAIT never scored)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import scalp_notify as sn  # noqa: E402
import scalp_relay  # noqa: E402
import sledgehammer_panel as sp  # noqa: E402


def test_owner_three_line_buy_and_sell_and_no_buy_without_a_target():
    import telegram_policy as tp
    assert sn.pred_buy("UP", 1.8e9, 0.30, None) is None                      # no credible target -> no BUY
    b = sn.pred_buy("UP", 1.8e9, 0.30, 0.65)
    assert b.splitlines()[1:] == ["🟢 BUY UP @ 30%", "SELL UP @ 65% — NEXT 2–5 MIN"] and b.splitlines()[0].startswith("BUY SIGNAL — ")
    assert tp.check("PRED_BUY", b) == (True, None) and "TESTING" not in b
    s = sn.pred_sell("UP", 1.8e9, 0.65, "TARGET REACHED")
    assert s.splitlines()[1:] == ["SELL UP @ 65%", "TARGET REACHED"] and tp.check("PRED_SELL", s)[0]
    assert tp.check("TESTING_BUY", sn.testing_buy("UP", 1.8e9, .3))[0] is False   # retired kinds refused


def test_relay_withholds_buys_without_target_dedupes_sides_and_only_sells_what_it_bought():
    sent = []
    r = scalp_relay.TestingRelay(lambda ts, kind, key, text, **kw: sent.append((kind, key)) or True,
                                 target=lambda d: d["ask"] + 0.10 if d["ask"] < 0.45 else None)
    tox, chart = r.hook("TOX"), r.hook("CHART")
    tox("BUY", {"ts": 1, "ticker": "M1", "side": "UP", "id": 1, "ask": .4})
    chart("BUY", {"ts": 2, "ticker": "M1", "side": "UP", "id": 9, "ask": .41})        # same side already open
    chart("SELL", {"ts": 3, "ticker": "M1", "side": "UP", "id": 9, "bid": .45})      # never relayed -> no SELL
    tox("SELL", {"ts": 4, "ticker": "M1", "side": "UP", "id": 1, "bid": .5, "reason": "TARGET REACHED"})
    tox("BUY", {"ts": 5, "ticker": "M1", "side": "DOWN", "id": 2, "ask": .6})         # no credible target -> withheld
    for k in range(3, 9):                                                            # no per-market cap
        tox("BUY", {"ts": 5 + k, "ticker": "M1", "side": "UP", "id": 10 + k, "ask": .4})
        tox("SELL", {"ts": 5.5 + k, "ticker": "M1", "side": "UP", "id": 10 + k, "bid": .41})
    kinds = [k for k, _ in sent]
    assert kinds[:2] == ["PRED_BUY", "PRED_SELL"] and kinds.count("PRED_BUY") == 7 and "TESTING_BUY" not in kinds


def test_no_sell_for_a_buy_that_was_not_delivered():
    sent, status = [], {}
    r = scalp_relay.TestingRelay(lambda ts, kind, key, text, **kw: sent.append(key) or True,
                                 delivered=lambda key: status.get(key) == "SENT", target=lambda d: 0.6)
    h = r.hook("TOX")
    h("BUY", {"ts": 1, "ticker": "M", "side": "UP", "id": 1, "ask": .4})
    h("SELL", {"ts": 2, "ticker": "M", "side": "UP", "id": 1, "bid": .45})
    assert sent == ["TB|TOX|1"]
    h("BUY", {"ts": 3, "ticker": "M", "side": "UP", "id": 2, "ask": .4})
    status["TB|TOX|2"] = "SENT"
    h("SELL", {"ts": 4, "ticker": "M", "side": "UP", "id": 2, "bid": .45})
    assert sent[-1] == "TS|TOX|2"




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


def test_panel_survives_stale_scanner_views_and_never_raises():
    stale = {"status": "DATA STALE", "open": 2}                    # stale view carries a COUNT (20:46Z crash)
    p = sp.build("t", stale, {"status": "DATA STALE", "open": 1}, None, None, None, None, False)
    e = {r["engine"]: r for r in p["engines"]}
    assert e["E"]["prediction"] == "3 open shadow scalp(s)"
    assert sp.safe_build("t", "not a dict", None, None, None, None, None, False)["status"] == "UNAVAILABLE"


def test_service_uses_the_guarded_panel():
    import inspect
    import smart_scalp_service as ss
    src = inspect.getsource(ss.main)
    assert "sledgehammer_panel.safe_build(" in src and "sledgehammer_panel.build(" not in src


def test_panel_keeps_unrecoverable_exits_visible_as_unscored():
    tox = {"signals": 5, "closed": 4, "scored": 3, "unscored": 1, "wins": 2, "net_total": -.1}
    board = sp.build("t", tox, {}, None, {}, {}, None, True)["scoreboard"]["B"]
    assert board["correct"] == 2 and board["incorrect"] == 1
    assert board["pending"] == 1 and board["unscored"] == 1
