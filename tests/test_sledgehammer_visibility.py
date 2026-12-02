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


def test_no_sell_for_a_buy_that_was_not_delivered():
    sent, status = [], {}
    r = scalp_relay.TestingRelay(lambda ts, kind, key, text, **kw: sent.append(key) or True,
                                 delivered=lambda key: status.get(key) == "SENT")
    h = r.hook("TOX")
    h("BUY", {"ts": 1, "ticker": "M", "side": "UP", "id": 1, "ask": .4})   # queued but e.g. kind disabled
    h("SELL", {"ts": 2, "ticker": "M", "side": "UP", "id": 1, "bid": .45})
    assert sent == ["TB|TOX|1"]
    h("BUY", {"ts": 3, "ticker": "M", "side": "UP", "id": 2, "ask": .4})
    status["TB|TOX|2"] = "SENT"
    h("SELL", {"ts": 4, "ticker": "M", "side": "UP", "id": 2, "bid": .45})
    assert sent[-1] == "TS|TOX|2"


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
