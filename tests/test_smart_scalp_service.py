"""SMART SCALP paper service: causal paper fills, several positions per market, HOLD through small dips,
hard limits, manual positions use YOUR price/qty, final-5 logged once, nothing is ever sent or ordered."""
import json
import sqlite3
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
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
    t, views = t0, []
    while t <= t1:
        ub = ub_of(t)
        e.add_row(OPEN + t, quote(ub, round(ub + 0.02, 2)), ref_of(t), OPEN + t - 0.5)
        views.append(e.step(OPEN + t))
        t += step
    return views


def kinds(e, kind):
    return e.ledger.db.execute("SELECT book, side, price, net, detail FROM events WHERE kind=?", (kind,)).fetchall()


def test_insufficient_data_until_volatility_is_known_then_no_trade(tmp_path):
    e = engine(tmp_path)
    views = feed(e, 0, 200, lambda t: 0.48, lambda t: 100000 + (t % 20) * 3)
    assert views[0]["status"] == "INSUFFICIENT DATA"
    assert views[-1]["status"] in ("NO TRADE", "WAIT", "BUY UP NOW", "BUY DOWN NOW")
    assert views[-1]["fair_up"] is not None


def test_step_computes_causal_basis_and_volatility_once_for_both_sides(tmp_path, monkeypatch):
    e = engine(tmp_path)
    feed(e, 0, 198, lambda t: .48, lambda t: 100000 + (t % 20) * 3)
    original = ss.sc.basis_and_sigma
    calls = []

    def tracked(rows, times, decision):
        calls.append(decision)
        return original(rows, times, decision)

    monkeypatch.setattr(ss.sc, "basis_and_sigma", tracked)
    view = feed(e, 200, 200, lambda t: .48, lambda t: 100000)[0]
    assert calls == [200.0]
    assert view["fair_up"] is not None


def test_dv_edge_signal_fills_causally_and_exits_at_target(tmp_path, monkeypatch):
    monkeypatch.setitem(ss.STRATEGIES, "S1_DV_EDGE", dict(ss.STRATEGIES["S1_DV_EDGE"], param=0.05,
                                                         exit=("grid", 0.05, 0.10, 120)))
    e = engine(tmp_path)
    # BTC jumps $150 above the strike at t=200 while the UP quote stays 48/50 -> fair UP >> ask -> S1 signal
    ref = lambda t: 100000 + (t % 20) * 3 + (150 if t >= 200 else 0)
    ub = lambda t: 0.48 if t < 240 else 0.70          # Kalshi catches up at t=240 -> target
    feed(e, 0, 300, ub, ref)
    sig = [r for r in kinds(e, "PAPER_SIGNAL") if r[0] == "S1_DV_EDGE"]
    fills = [r for r in kinds(e, "PAPER_FILL") if r[0] == "S1_DV_EDGE"]
    exits = [r for r in kinds(e, "PAPER_EXIT") if r[0] == "S1_DV_EDGE"]
    assert sig and all(json.loads(f[4])["fill_delay"] >= ss.sc.LATENCY_S for f in fills)
    tgt = [x for x in exits if json.loads(x[4])["reason"] == "target reached"]
    assert tgt and tgt[0][1] == "UP" and json.loads(tgt[0][4])["entry"] == 0.50
    assert tgt[0][3] == pytest.approx(0.70 - 0.50 - 0.02 - 0.02)
    assert all(json.loads(x[4])["reason"] in ("target reached", "time limit", "risk limit") for x in exits)


def test_several_positions_per_market_with_cooldown_and_cap(tmp_path, monkeypatch):
    monkeypatch.setitem(ss.STRATEGIES, "S1_DV_EDGE", dict(ss.STRATEGIES["S1_DV_EDGE"], param=0.05,
                                                         exit=("grid", 0.05, 0.10, 120)))
    e = engine(tmp_path)
    ref = lambda t: 100000 + (t % 20) * 3 + (200 if t >= 150 else 0)
    feed(e, 0, 400, lambda t: 0.48, ref)                 # edge persists, quote never moves
    fills = [json.loads(r[4])["decided_t"] for r in kinds(e, "PAPER_FILL") if r[0] == "S1_DV_EDGE"]
    assert len(fills) >= 2
    assert all(b - a >= ss.ENTRY_COOLDOWN_S - 1e-6 for a, b in zip(fills, fills[1:]))
    assert max(sum(1 for p in e.positions.values() if p.book == "S1_DV_EDGE"), 0) <= ss.sc.MAX_OPEN


def test_manual_position_holds_through_small_dip_and_exits_at_risk_limit(tmp_path):
    e = engine(tmp_path)
    feed(e, 0, 150, lambda t: 0.48, lambda t: 100000 + (t % 20) * 3)
    pid = e.manual_buy({"side": "UP", "price": 0.50, "qty": 3, "risk_limit": 0.10}, OPEN + 150)
    v = feed(e, 152, 160, lambda t: 0.47, lambda t: 100000 + (t % 20) * 3)[-1]
    a = next(x for x in v["manual"] if x["id"] == pid)
    assert a["action"] == "HOLD" and a["net_est"] < 0                    # small dip: HOLD, not panic
    v = feed(e, 162, 166, lambda t: 0.38, lambda t: 100000 + (t % 20) * 3)[-1]
    a = next(x for x in v["manual"] if x["id"] == pid)
    assert a["action"] == "EXIT NOW" and a["reason"] == "risk limit"
    assert pid in e.positions                                            # never auto-sold: you confirm the sale
    net = e.manual_sell({"id": pid, "price": 0.38}, OPEN + 170)
    assert net == pytest.approx(3 * (0.38 - 0.50) - ss.sc.fee(0.38, 3) - ss.sc.fee(0.50, 3))
    assert pid not in e.positions


def test_manual_buy_validation(tmp_path):
    e = engine(tmp_path)
    for bad in ({"side": "SIDEWAYS", "price": 0.5, "qty": 1}, {"side": "UP", "price": 50, "qty": 1},
                {"side": "UP", "price": 0.5, "qty": 0}, {"side": "UP", "price": 0.5, "qty": 1, "ticker": "OTHER"}):
        with pytest.raises(ValueError):
            e.manual_buy(bad, OPEN + 10)
    for invalid in (float("nan"), float("inf"), -.1, 1.1):
        with pytest.raises(ValueError):
            e.manual_buy({"side": "UP", "price": .5, "qty": 1, "risk_limit": invalid}, OPEN + 10)
    with pytest.raises(ValueError):
        e.manual_buy({"side": "UP", "price": .5, "qty": 1}, OPEN + 900)


def test_manual_confirmation_retries_are_idempotent_across_restart(tmp_path):
    e = engine(tmp_path)
    buy = {"side": "DOWN", "qty": 1, "price": .5, "confirmation_id": "9cce549f-07c6-4d17-8284-2c0cf78d9df8"}
    pid = e.manual_buy(buy, OPEN + 30)
    restored = ss.Engine(e.ledger)
    restored.restore(OPEN + 31)
    assert restored.manual_buy(buy, OPEN + 31) == pid
    with pytest.raises(ValueError, match="different fill"):
        restored.manual_buy({**buy, "qty": 2}, OPEN + 31)
    sell = {"id":pid, "price":.6, "confirmation_id":"8d3e2f41-0296-4833-a45a-340cb7917a2a"}
    net = restored.manual_sell(sell, OPEN + 32)
    assert restored.manual_sell(sell, OPEN + 33) == net
    assert len(kinds(e, "MANUAL_BUY_CONFIRMED")) == len(kinds(e, "MANUAL_SELL_CONFIRMED")) == 1


def test_manual_origin_needs_real_host_or_explicit_proxy_origin():
    assert ss.manual_origin_allowed("https://private.test", "private.test")
    assert not ss.manual_origin_allowed("http://private.test", "private.test")
    assert not ss.manual_origin_allowed("https://private.test", "127.0.0.1:8770")
    assert ss.manual_origin_allowed("https://private.test", "127.0.0.1:8770", "https://private.test")
    assert not ss.manual_origin_allowed("https://private.test/", "private.test")


def test_loopback_api_preserves_executable_quotes_and_only_records_manual_fills(tmp_path, monkeypatch):
    e = engine(tmp_path)
    e.state["market"] = feed(e, 0, 110, lambda t: .48, lambda t: 100000 + t % 20)[-1]
    e.state["performance"] = ss.performance(e.ledger)
    monkeypatch.setattr(ss, "PORT", 0)
    monkeypatch.setattr(ss, "now_ts", lambda: OPEN + 110)
    server = ss.serve(e, e.ledger)
    base = f"http://127.0.0.1:{server.server_port}"
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def confirm(origin, route="/api/manual/buy", **headers):
        return urllib.request.Request(
            base + route, data=b'{"side":"DOWN","price":0.52,"qty":1}',
            headers={"Content-Type": "application/json", "Origin": origin, **headers},
        )

    try:
        with client.open(base + "/api/status", timeout=3) as response:
            data = json.load(response)
        assert data["market"]["quote"]["ua"] == .50
        with client.open(base + "/scalp/api/status", timeout=3) as response:
            assert json.load(response) == data
        with client.open(base + "/scalp/", timeout=3) as response:
            assert b"CONFIRMED MANUAL FILLS" in response.read()
        with pytest.raises(urllib.error.HTTPError) as wrong_route:
            client.open(base + "/broken/api/status", timeout=3)
        assert wrong_route.value.code == 404
        with pytest.raises(urllib.error.HTTPError) as forged_proxy:
            client.open(confirm("https://unrelated.invalid", **{"X-Forwarded-Host": "unrelated.invalid"}), timeout=3)
        assert forged_proxy.value.code == 403
        with pytest.raises(urllib.error.HTTPError) as denied:
            client.open(confirm("https://unrelated.invalid"), timeout=3)
        assert denied.value.code == 403
        with client.open(confirm(base, route="/scalp/api/manual/buy"), timeout=3) as response:
            recorded = json.load(response)
        assert recorded["order_placed"] is False and e.positions[recorded["id"]].manual
        rows = kinds(e, "MANUAL_BUY_CONFIRMED")
        assert len(rows) == 1 and rows[0][1] == "DOWN"
    finally:
        server.shutdown()
        server.server_close()


def test_final5_logged_once_and_previews_never_claim_validation(tmp_path):
    e = engine(tmp_path)
    feed(e, 590, 610, lambda t: 0.80, lambda t: 100100 + (t % 20) * 3)
    rows = e.ledger.db.execute("SELECT forecast, p_up_kalshi FROM final5").fetchall()
    assert rows == [("UP", pytest.approx(0.81))]
    texts = [p["text"] for p in e.previews]
    assert any("FINAL 5-MINUTE OUTLOOK" in t and "Trade: NO TRADE" in t for t in texts)
    assert not any("ACTION: BUY" in t for t in texts)                    # provisional rules never say BUY for real
    sent = e.ledger.db.execute("SELECT COUNT(*) FROM events WHERE kind='TELEGRAM_PREVIEW_NOT_SENT'").fetchone()[0]
    assert sent == len(texts)


def test_ledger_is_append_only(tmp_path):
    e = engine(tmp_path)
    with pytest.raises(Exception):
        e.ledger.db.execute("UPDATE events SET net=1")


def test_parse_book_maps_no_bids_to_up_asks():
    q = ss.parse_book({"orderbook_fp": {"yes_dollars": [["0.40", "10"], ["0.45", "7"]],
                                        "no_dollars": [["0.50", "3"], ["0.52", "9"]]}})
    assert (q["ub"], q["ubs"], q["ua"], q["uas"]) == (0.45, 7.0, 0.48, 9.0)
    assert (q["db"], q["da"], q["das"]) == (0.52, 0.55, 7.0)
    assert ss.parse_book({"orderbook": {"yes": [[45, 7]], "no": None}})["ua"] is None


def test_performance_counts_missed_fills_and_losses(tmp_path):
    e = engine(tmp_path)
    e.ledger.add(OPEN, "PAPER_SIGNAL", "S1_DV_EDGE", version=ss.STRATEGY_VERSION)
    e.ledger.add(OPEN, "PAPER_MISSED", "S1_DV_EDGE", version=ss.STRATEGY_VERSION)
    e.ledger.add(OPEN, "PAPER_SIGNAL", "S1_DV_EDGE", version=ss.STRATEGY_VERSION)
    e.ledger.add(OPEN, "PAPER_FILL", "S1_DV_EDGE", version=ss.STRATEGY_VERSION)
    e.ledger.add(OPEN, "PAPER_EXIT", "S1_DV_EDGE", net=-0.07, hold_s=60, worst=-0.07, version=ss.STRATEGY_VERSION)
    b = ss.performance(e.ledger)["books"]["S1_DV_EDGE"]
    assert (b["signals"], b["missed"], b["closed"], b["win_rate"], b["fill_rate"]) == (2, 1, 1, 0.0, 0.5)
    assert b["net"] == pytest.approx(-0.07) and b["dips"] == 1 and b["dip_recovered"] == 0


def test_mid_market_start_has_no_opening_anchor_and_s1_never_fires(tmp_path):
    e = ss.Engine(ss.Ledger(tmp_path / "l.sqlite3"))
    e.new_market({"ticker": "KXBTC15M-MID", "opens": OPEN - 240, "closes": OPEN + 660, "strike": 100000.0}, OPEN)
    t = 240.0
    while t <= 600:
        e.add_row(OPEN + t - 240, quote(0.48, 0.50), 100000 + (t % 20) * 3 + (300 if t > 400 else 0), OPEN + t - 240.5)
        v = e.step(OPEN + t - 240)
        t += 2
    assert v["fair_up"] is None and v["status"] == "INSUFFICIENT DATA"
    assert not [r for r in kinds(e, "PAPER_SIGNAL") if r[0] == "S1_DV_EDGE"]
    m = json.loads(e.ledger.db.execute("SELECT detail FROM events WHERE kind='MARKET'").fetchone()[0])
    assert m["opening_anchor"].startswith("UNAVAILABLE")


def test_data_defect_events_exclude_book_ticker_from_performance(tmp_path):
    e = engine(tmp_path)
    e.ledger.add(OPEN, "PAPER_EXIT", "S1_DV_EDGE", "BAD", net=-0.1, version=ss.STRATEGY_VERSION)
    e.ledger.add(OPEN, "PAPER_EXIT", "S1_DV_EDGE", "GOOD", net=0.05, version=ss.STRATEGY_VERSION)
    e.ledger.add(OPEN, "DATA_DEFECT", "system", "BAD", books=["S1_DV_EDGE"], reason="test")
    p = ss.performance(e.ledger)
    assert p["books"]["S1_DV_EDGE"]["closed"] == 1 and p["books"]["S1_DV_EDGE"]["net"] == pytest.approx(0.05)
    assert p["excluded_for_data_defects"] == ["S1_DV_EDGE BAD"]


def test_exit_records_decision_bid_and_net(tmp_path, monkeypatch):
    monkeypatch.setitem(ss.STRATEGIES, "S1_DV_EDGE", dict(ss.STRATEGIES["S1_DV_EDGE"], param=0.05,
                                                         exit=("grid", 0.05, 0.10, 120)))
    e = engine(tmp_path)
    ref = lambda t: 100000 + (t % 20) * 3 + (150 if t >= 200 else 0)
    feed(e, 0, 300, lambda t: 0.48 if t < 240 else 0.70, ref)
    d = [json.loads(r[4]) for r in kinds(e, "PAPER_EXIT")]
    assert d and all("decision_bid" in x and "decision_net" in x and "decided_t" in x for x in d)


def test_performance_reports_target_hit_rate_and_entry_bands(tmp_path):
    e = engine(tmp_path)
    e.ledger.add(OPEN, "PAPER_EXIT", "S2_MOMENTUM_LAG", "M", net=0.05, entry=0.20,
                 reason="target reached", target_net=.05, version=ss.STRATEGY_VERSION)
    e.ledger.add(OPEN, "PAPER_EXIT", "S2_MOMENTUM_LAG", "M", net=-0.10, entry=0.55,
                 reason="risk limit", target_net=.05, version=ss.STRATEGY_VERSION)
    b = ss.performance(e.ledger)["books"]["S2_MOMENTUM_LAG"]          # a book whose policy has a target
    assert b["target_hit_rate"] == 0.5 and b["exit_reasons"] == {"target reached": 1, "risk limit": 1}
    assert b["by_entry_band"]["10-30c"] == {"closed": 1, "wins": 1, "net": 0.05}
    assert b["by_entry_band"]["50-70c"]["wins"] == 0


def test_performance_uses_each_books_policy_and_chronological_drawdown(tmp_path):
    e = engine(tmp_path)
    for book in ("S2_MOMENTUM_LAG", "S2_MOMENTUM_LAG_SETTLE"):
        target = .05 if book == "S2_MOMENTUM_LAG" else None
        metadata = {"target_net": target, "version": ss.STRATEGY_VERSION}
        e.ledger.add(OPEN + 4, "PAPER_EXIT", book, net=.04, reason="target reached", **metadata)
        e.ledger.add(OPEN + 3, "PAPER_EXIT", book, net=-.04, **metadata)
        e.ledger.add(OPEN + 1, "PAPER_EXIT", book, net=.05, **metadata)
        e.ledger.add(OPEN + 2, "PAPER_EXIT", book, net=-.04, **metadata)
    books = ss.performance(e.ledger)["books"]
    assert books["S2_MOMENTUM_LAG"]["target_hit_rate"] == .25
    assert books["S2_MOMENTUM_LAG_SETTLE"]["target_hit_rate"] is None
    assert books["S2_MOMENTUM_LAG"]["max_dd"] == pytest.approx(-.08)


def test_target_hit_rate_uses_executed_net_and_excludes_missing_policies(tmp_path):
    e = engine(tmp_path)
    book = "S2_MOMENTUM_LAG"
    e.ledger.add(OPEN + 1, "PAPER_EXIT", book, net=.03, reason="target reached", target_net=.05,
                 version=ss.STRATEGY_VERSION)
    e.ledger.add(OPEN + 2, "PAPER_EXIT", book, net=.20, reason="target reached",
                 version=ss.STRATEGY_VERSION)
    perf = ss.performance(e.ledger)["books"][book]
    assert perf["target_hit_rate"] == 0.0
    assert perf["target_hit_sample"] == 1


def test_no_spike_is_counted_after_its_deadline(tmp_path):
    e = engine(tmp_path)
    e.spike_watch.append(["S1_DV_EDGE", e.market["ticker"], "UP", .50, 100, -ss.math.inf, 1])
    feed(e, 222, 222, lambda t: .80, lambda t: 100100)
    out = json.loads(kinds(e, "SIGNAL_OUTCOME")[0][4])
    assert out["spike"] is None and out["best_net"] is None


def test_feed_gap_does_not_turn_unobserved_spike_into_a_loss(tmp_path):
    e = engine(tmp_path)
    e.spike_watch.append(["S1_DV_EDGE", e.market["ticker"], "UP", .50, 100, -ss.math.inf, 1])
    feed(e, 102, 106, lambda _: .48, lambda _: 100100)
    feed(e, 212, 220, lambda _: .48, lambda _: 100100)
    out = json.loads(kinds(e, "SIGNAL_OUTCOME")[0][4])
    assert out["best_net"] < 0 and out["spike"] is None
    boards = ss.performance(e.ledger)["scoreboards"]
    assert boards["theoretical_spikes"]["S1_DV_EDGE"]["spike_unscored"] == 1


def test_manual_hold_uses_bid_for_thesis_and_waits_without_a_fresh_quote(tmp_path):
    e = engine(tmp_path)
    pid = e.manual_buy({"side": "UP", "qty": 1, "price": .55, "risk_limit": .30}, OPEN + 100)
    e.add_row(OPEN + 100, quote(.50, .59), 100000, OPEN + 99)
    pos = e.positions[pid]
    result = e.manage(pos, 100, OPEN + 100, {"fair": .52, "edge": -.07}, 1)
    assert result["action"] == "HOLD"
    result = e.manage(pos, 112, OPEN + 112, None, 1)
    assert result["action"] == "WAIT" and result["bid"] is None
    e.manual_sell({"id": pid, "price": .56}, OPEN + 113)
    boards = ss.performance(e.ledger)["scoreboards"]
    assert boards["manual_confirmed"]["closed"] == 1 and "manual" not in boards["paper"]
    assert "manual" not in boards["theoretical_spikes"]


def test_duplicate_out_of_order_and_future_book_receipts_dont_pollute_history(tmp_path):
    e = engine(tmp_path)
    e.add_row(OPEN + 100, quote(.48, .50), 100000, OPEN + 99)
    e.add_row(OPEN + 100, quote(.80, .82), 100100, OPEN + 99)
    e.add_row(OPEN + 99, quote(.80, .82), 100100, OPEN + 98)
    e.add_row(OPEN + 101, quote(.80, .82), 100100, OPEN + 100, quote_received_at=OPEN + 102)
    assert e.times == [100.0]
    assert e.rows[0]["ub"] == .48


def test_market_orders_do_not_reuse_pre_latency_or_insufficient_depth_quotes(tmp_path):
    e = engine(tmp_path)
    pending = ("S1_DV_EDGE", "UP", 100, .55, 1)
    e.pending_entries.append(pending)
    e.add_row(OPEN + 100, quote(.48, .50), 100000, OPEN + 99)
    e.step(OPEN + 102)
    assert not kinds(e, "PAPER_FILL")
    assert pending in e.pending_entries
    e.add_row(OPEN + 103, quote(.48, .50, size=.5), 100000, OPEN + 102)
    e.step(OPEN + 103)
    assert not kinds(e, "PAPER_FILL") and kinds(e, "PAPER_MISSED")
    assert pending not in e.pending_entries


def test_pending_exit_cannot_use_pre_latency_quote_or_trade_at_close(tmp_path):
    e = engine(tmp_path)
    pos = ss.Position(90, "S1_DV_EDGE", e.market["ticker"], "UP", .50, 1,
                      110, OPEN + 110, ("grid", .05, .10, 240))
    pos.pending_exit = (118, "target reached", .80, .26)
    e.positions[pos.id] = pos
    e.add_row(OPEN + 118, quote(.80, .82), 100100, OPEN + 117)
    e.step(OPEN + 120)
    assert pos.id in e.positions and not kinds(e, "PAPER_EXIT")
    e.step(OPEN + 900)
    assert pos.id in e.positions and not kinds(e, "PAPER_EXIT")


def test_restart_restores_current_market_cooldown_and_realized_loss(tmp_path):
    e = engine(tmp_path)
    ticker, book = e.market["ticker"], "S2_MOMENTUM_LAG"
    e.ledger.add(OPEN + 530, "PAPER_SIGNAL", book, ticker, "UP", 1, .52, t=530)
    e.ledger.add(OPEN + 532, "PAPER_FILL", book, ticker, "UP", 1, .52, .02, decided_t=530, fill_delay=2)
    e.ledger.add(OPEN + 546, "PAPER_EXIT", book, ticker, "UP", 1, .15, .01, -.40)
    restarted = ss.Engine(e.ledger)
    assert restarted.restore(OPEN + 550) == []
    restarted.new_market(e.market, OPEN + 550)
    assert restarted.last_entry[(book, ticker)] == 530
    assert restarted.session[(book, ticker)] == pytest.approx(-.40)


def test_restart_cannot_discard_a_paper_hard_stop_or_duplicate_its_fill(tmp_path):
    e = engine(tmp_path)
    pid = e.ledger.add(OPEN + 112, "PAPER_FILL", "S2_MOMENTUM_LAG", e.market["ticker"], "UP", 1, .50, .02,
                       decided_t=110, fill_delay=2, version=ss.STRATEGY_VERSION,
                       exit_policy=["grid", .05, .10, 240])
    e.restore(OPEN + 119)
    feed(e, 120, 120, lambda t: .36, lambda t: 100000)
    requested = e.positions[pid].pending_exit
    assert requested and requested[1] == "risk limit"
    restarted = ss.Engine(e.ledger)
    assert restarted.restore(OPEN + 121) == [pid]
    assert restarted.positions[pid].pending_exit == requested
    restarted.new_market(e.market, OPEN + 121)
    feed(restarted, 122, 124, lambda t: .51, lambda t: 100000)
    assert len(kinds(e, "PAPER_EXIT_REQUEST")) == len(kinds(e, "PAPER_EXIT")) == 1
    assert ss.Engine(e.ledger).restore(OPEN + 125) == []


def test_final5_cannot_reconstruct_near_settlement_or_duplicate_after_restart(tmp_path):
    e = engine(tmp_path)
    feed(e, 870, 872, lambda t: .95, lambda t: 100100)
    assert not e.ledger.db.execute("SELECT * FROM final5").fetchall()
    e = engine(tmp_path)
    feed(e, 600, 600, lambda t: .80, lambda t: 100100)
    e2 = ss.Engine(e.ledger)
    e2.new_market(e.market, OPEN + 601)
    feed(e2, 602, 602, lambda t: .10, lambda t: 99900)
    assert e2.ledger.db.execute("SELECT forecast FROM final5").fetchall() == [("UP",)]
    assert not e2.previews


def test_final5_audit_excludes_legacy_late_rows_and_never_implies_perfect_brier(tmp_path):
    e = engine(tmp_path)
    e.ledger.db.executemany(
        "INSERT INTO final5(ticker,ts,p_up_kalshi,forecast,outcome,detail) VALUES(?,?,?,?,?,?)",
        [("late", OPEN + 870, .97, "UP", "UP", '{"t": 870}'),
         ("fallback", OPEN + 600, None, "UP", "UP", '{"t": 600}'),
         ("invalid", OPEN + 600, 1.1, "UP", "UP", '{"t": 600}')],
    )
    result = ss.performance(e.ledger)["final5"]
    assert result["scored_markets"] == 0 and result["legacy_unverified"] == 2 and result["excluded_timing"] == 1
    assert result["calls"] == 0 and result["brier_sample"] == 0 and result["brier_kalshi"] is None


def test_parse_book_rejects_crossed_and_malformed_levels():
    book = {"orderbook_fp": {"yes_dollars": [[.45, 5], [.77, 0], "malformed", ["NaN", 50]],
                             "no_dollars": [[.51, 5], [.90, "Infinity"]]}}
    row = ss.parse_book(book)
    assert row["ub"] == .45 and row["ua"] == .49
    crossed = ss.parse_book({"orderbook": {"yes": [[60, 3]], "no": [[70, 3]]}})
    assert all(crossed[key] is None for key in ss.sc.QUOTE_COLS)


def test_final5_down_call_shows_probability_of_down(tmp_path):
    e = engine(tmp_path)
    feed(e, 590, 610, lambda t: 0.10, lambda t: 99800 + (t % 20) * 3)
    txt = next(p["text"] for p in e.previews if "FINAL 5-MINUTE" in p["text"])
    assert "Official settlement forecast: DOWN (89% unvalidated)" in txt  # 1 - mid(0.10, 0.12)


def test_frozen_books_match_the_development_selection():
    import json as _j
    sel = _j.load(open(Path(__file__).resolve().parents[1] / "research_artifacts/scalp1/selection_dev.json"))
    frozen = {(b["strategy"], b["mode"]): (b["param"], tuple(b["policy"])) for b in sel["selection"]}
    for book, cfg in ss.STRATEGIES.items():
        if book == "S0_CONTROL" or book in ss.RESEARCH_BOOKS:
            continue
        mode = "settle" if cfg["exit"][0] == "settle" else "scalp"
        assert frozen[(cfg["rule"], mode)] == (cfg["param"], tuple(cfg["exit"])), book


def test_thesis_exit_settle_hold_and_trailing(tmp_path):
    e = engine(tmp_path)
    feed(e, 0, 150, lambda t: 0.48, lambda t: 100000 + (t % 20) * 3)
    fm = 1.0
    mk = lambda pid, book, side, entry, policy: ss.Position(pid, book, "KXBTC15M-TEST", side, entry, 1,
                                                            150, OPEN + 150, policy)
    th, st, tr = mk(901, "S1_DV_EDGE", "UP", 0.45, ("thesis", None, 0.20, 240)),         mk(902, "S1_DV_EDGE_SETTLE", "UP", 0.45, ("settle", None, None, None)),         mk(903, "S0_CONTROL", "UP", 0.40, ("trail", 0.05, None, 240))
    for p_ in (th, st, tr):
        e.positions[p_.id] = p_
    # fair UP is ~0.5 (BTC at the strike) while the UP ask is 0.50 -> edge ~0 ; push BTC $100 below -> fair < ask
    feed(e, 152, 160, lambda t: 0.48, lambda t: 99900 + (t % 20) * 3)
    assert th.pending_exit and th.pending_exit[1].startswith("thesis broken")
    assert st.pending_exit is None                                    # settle book never exits early
    tr.best = 0.10                                                    # had +10c; net now 0.48-0.40-.04 = +.04 <= .05
    v = feed(e, 162, 164, lambda t: 0.48, lambda t: 99900 + (t % 20) * 3)
    assert tr.pending_exit and tr.pending_exit[1] == "trailing profit protection"


def test_restart_restores_open_positions_and_matches_exits(tmp_path):
    e = engine(tmp_path)
    feed(e, 0, 150, lambda t: 0.48, lambda t: 100000 + (t % 20) * 3)
    mp = e.manual_buy({"side": "DOWN", "price": 0.52, "qty": 2, "risk_limit": 0.08}, OPEN + 150)
    a = e.ledger.add(OPEN, "PAPER_FILL", "S2_MOMENTUM_LAG_SETTLE", "KXBTC15M-TEST", "UP", 1, 0.40, 0.02,
                     decided_t=100, fill_delay=2, exit_policy=["settle", None, None, None])
    e.ledger.add(OPEN, "PAPER_FILL", "S1_DV_EDGE", "OLD", "UP", 1, 0.45, 0.02, decided_t=50, fill_delay=2,
                 version="provisional-2026-11-29")
    c = e.ledger.add(OPEN, "PAPER_FILL", "S1_DV_EDGE", "OLD", "UP", 1, 0.46, 0.02, decided_t=90, fill_delay=2,
                     version="provisional-2026-11-29")
    e.ledger.add(OPEN, "PAPER_EXIT", "S1_DV_EDGE", "OLD", "UP", 1, 0.50, 0.02, 0.01)      # legacy exit, no id -> FIFO
    pre = {p.id for p in e.positions.values() if not p.manual}
    e2 = ss.Engine(e.ledger)
    restored = set(e2.restore(OPEN + 200))
    assert {mp, a, c} <= restored and not (restored - {mp, a, c} - pre)
    assert e2.positions[a].exit_policy == ("settle", None, None, None) and e2.positions[a].opened_t == 102
    assert e2.positions[c].exit_policy == ("grid", 0.05, 0.10, 120)
    assert e2.positions[mp].manual and e2.positions[mp].qty == 2 and e2.positions[mp].exit_policy[2] == 0.08
    e2.settle_leftovers(OPEN + 1000, {"OLD": "UP", "KXBTC15M-TEST": "DOWN"})
    rows = e2.ledger.db.execute("SELECT book, net, detail FROM events WHERE kind='PAPER_SETTLED'").fetchall()
    got = {json.loads(d)["position_id"]: (bk, round(n, 4), json.loads(d)["reason"]) for bk, n, d in rows}
    assert got[a] == ("S2_MOMENTUM_LAG_SETTLE", round(-0.40 - 0.02, 4), "held to settlement (policy)")
    assert got[c][1] == round(1 - 0.46 - 0.02, 4)
    assert mp in e2.positions                              # your manual position is never settled for you
    e3 = ss.Engine(e.ledger)
    assert mp in e3.restore(OPEN + 1100) and a not in e3.positions and c not in e3.positions


def test_every_signal_gets_a_spike_outcome_and_control_comparison(tmp_path, monkeypatch):
    monkeypatch.setitem(ss.STRATEGIES, "S1_DV_EDGE", dict(ss.STRATEGIES["S1_DV_EDGE"], param=0.05,
                                                         exit=("grid", 0.05, 0.10, 120)))
    e = engine(tmp_path)
    ref = lambda t: 100000 + (t % 20) * 3 + (150 if t >= 200 else 0)
    feed(e, 0, 500, lambda t: 0.48 if t < 240 else 0.70, ref)
    sig = e.ledger.db.execute("SELECT id FROM events WHERE kind='PAPER_SIGNAL'").fetchall()
    out = [json.loads(d) for (d,) in e.ledger.db.execute("SELECT detail FROM events WHERE kind='SIGNAL_OUTCOME'")]
    scored = {o["signal_id"] for o in out}
    assert scored and scored <= {i for (i,) in sig}
    still = {w[6] for w in e.spike_watch}
    assert scored | still == {i for (i,) in sig}                  # every signal is scored or still in its window
    s1 = [o for o in out if o["spike"]]
    assert s1 and all(o["best_net"] >= ss.SPIKE_NET - 1e-9 for o in s1)
    p = ss.performance(e.ledger)["books"]
    assert p["S1_DV_EDGE"]["spike_accuracy"] is not None and "net_per_trade_vs_control" in p["S1_DV_EDGE"]


def test_rollover_records_unfilled_pending_entries_as_missed(tmp_path):
    e = engine(tmp_path)
    e.pending_entries.append(("S1_DV_EDGE", "UP", 890.0, 0.5, 1))
    e.new_market({"ticker": "KXBTC15M-NEXT", "opens": OPEN + 900, "closes": OPEN + 1800, "strike": 1.0}, OPEN + 900)
    r = e.ledger.db.execute("SELECT ticker, detail FROM events WHERE kind='PAPER_MISSED'").fetchone()
    assert r[0] == "KXBTC15M-TEST" and json.loads(r[1])["reason"] == "market closed before a fill"


def test_restart_restores_session_cooldown_and_final5(tmp_path):
    e = engine(tmp_path)
    e.ledger.add(OPEN, "PAPER_EXIT", "S2_MOMENTUM_LAG", "KXBTC15M-TEST", net=-0.30)
    e.ledger.add(OPEN, "PAPER_SIGNAL", "S2_MOMENTUM_LAG", "KXBTC15M-TEST", t=400.0)
    e.ledger.db.execute("INSERT INTO final5(ticker, ts, forecast) VALUES('KXBTC15M-TEST', 1, 'UP')")
    e2 = ss.Engine(e.ledger)
    e2.restore(OPEN + 500)
    assert e2.session[("S2_MOMENTUM_LAG", "KXBTC15M-TEST")] == pytest.approx(-0.30)
    assert e2.last_entry[("S2_MOMENTUM_LAG", "KXBTC15M-TEST")] == 400.0
    assert "KXBTC15M-TEST" in e2.final5_done


def test_final5_prediction_is_immutable_and_official_outcome_can_be_set_once(tmp_path):
    e = engine(tmp_path)
    e.ledger.db.execute(
        "INSERT INTO final5(ticker,ts,p_up_kalshi,forecast,detail) VALUES(?,?,?,?,?)",
        ("KXBTC15M-TEST", OPEN + 600, .7, "UP", '{"t":600}'),
    )
    e.ledger.db.commit()

    with pytest.raises(sqlite3.IntegrityError, match="prediction is immutable"):
        e.ledger.db.execute("UPDATE final5 SET forecast='DOWN' WHERE ticker='KXBTC15M-TEST'")
    e.ledger.db.execute("UPDATE final5 SET outcome='UP' WHERE ticker='KXBTC15M-TEST'")
    with pytest.raises(sqlite3.IntegrityError, match="outcome can only be recorded once"):
        e.ledger.db.execute("UPDATE final5 SET outcome='DOWN' WHERE ticker='KXBTC15M-TEST'")
    with pytest.raises(sqlite3.IntegrityError, match="predictions are immutable"):
        e.ledger.db.execute("DELETE FROM final5 WHERE ticker='KXBTC15M-TEST'")


def test_s2_does_not_need_fair_value_like_the_replay(tmp_path):
    e = ss.Engine(ss.Ledger(tmp_path / "l.sqlite3"))
    e.new_market({"ticker": "KXBTC15M-MID", "opens": OPEN - 300, "closes": OPEN + 600, "strike": 100000.0}, OPEN)
    t = 300.0                                       # mid-market start: no opening anchor -> fair is None
    while t <= 560:
        jump = 400 if t >= 520 else 0               # sharp BTC move, Kalshi quote unchanged -> S2 condition
        e.add_row(OPEN + t - 300, quote(0.48, 0.50), 100000 + (t % 20) * 3 + jump, OPEN + t - 300.5)
        v = e.step(OPEN + t - 300)
        t += 2
    assert v["fair_up"] is None
    assert [r for r in kinds(e, "PAPER_SIGNAL") if r[0].startswith("S2_MOMENTUM_LAG")]
    assert not [r for r in kinds(e, "PAPER_SIGNAL") if r[0].startswith("S1_DV_EDGE")]


def test_final5_ignores_a_one_sided_book(tmp_path):
    e = engine(tmp_path)
    feed(e, 590, 610, lambda t: 0.02, lambda t: 100000 + (t % 20) * 3)      # 2c / 98c ... spread 0.02? keep wide:
    e2 = engine(tmp_path / "b")
    t = 590
    while t <= 610:
        e2.add_row(OPEN + t, {**quote(0.02, 0.98)}, 100000 + (t % 20) * 3, OPEN + t - 0.5)
        e2.step(OPEN + t)
        t += 2
    r = e2.ledger.db.execute("SELECT p_up_kalshi, forecast FROM final5").fetchone()
    assert r[0] is None                                                    # 96c spread is not a probability


def test_status_reports_unrealized_and_performance_breakdowns(tmp_path):
    e = engine(tmp_path)
    feed(e, 0, 150, lambda t: 0.48, lambda t: 100000 + (t % 20) * 3)
    pos = ss.Position(77, "S2_MOMENTUM_LAG", "KXBTC15M-TEST", "UP", 0.40, 1, 150, OPEN + 150, ("grid", .15, .2, 240))
    assert e.unrealized(pos) == pytest.approx(0.48 - 0.40 - 0.02 - 0.02)
    assert e.unrealized(pos, OPEN + 161) is None
    f = e.ledger.add(OPEN, "PAPER_FILL", "S2_MOMENTUM_LAG", "KXBTC15M-TEST", "DOWN", 1, 0.4, decided_t=350,
                     fill_delay=2, version=ss.STRATEGY_VERSION)
    for n in (-0.1, -0.1, 0.2):
        e.ledger.add(OPEN, "PAPER_EXIT", "S2_MOMENTUM_LAG", "KXBTC15M-TEST", "DOWN", net=n, position_id=f,
                     concurrent_at_entry=True, version=ss.STRATEGY_VERSION)
    b = ss.performance(e.ledger)
    s2 = b["books"]["S2_MOMENTUM_LAG"]
    assert s2["longest_losing_streak"] == 2 and s2["by_side"]["DOWN"]["closed"] == 3
    assert s2["by_minute"]["5-10m"]["closed"] == 3 and s2["opened_while_another_open"]["closed"] == 3
    assert b["overall_rule_books"]["completed"] == 3


def test_restart_closes_interrupted_spike_windows_and_pending_entries(tmp_path):
    e = engine(tmp_path)
    s1 = e.ledger.add(OPEN, "PAPER_SIGNAL", "S2_MOMENTUM_LAG", "KXBTC15M-TEST", "UP", 1, 0.40, t=300.0, version=ss.STRATEGY_VERSION)
    s2 = e.ledger.add(OPEN, "PAPER_SIGNAL", "S2_MOMENTUM_LAG", "KXBTC15M-TEST", "UP", 1, 0.41, t=360.0, version=ss.STRATEGY_VERSION)
    e.ledger.add(OPEN, "PAPER_FILL", "S2_MOMENTUM_LAG", "KXBTC15M-TEST", "UP", 1, 0.40, decided_t=300.0, fill_delay=2, version=ss.STRATEGY_VERSION)
    e.ledger.add(OPEN, "SIGNAL_OUTCOME", "S2_MOMENTUM_LAG", "KXBTC15M-TEST", "UP", signal_id=s1, spike=True, version=ss.STRATEGY_VERSION)
    e2 = ss.Engine(e.ledger)
    e2.restore(OPEN + 400)
    out = [json.loads(d) for (d,) in e.ledger.db.execute("SELECT detail FROM events WHERE kind='SIGNAL_OUTCOME'")]
    assert sorted(o["signal_id"] for o in out) == [s1, s2]
    assert [o for o in out if o["signal_id"] == s2][0]["spike"] is None
    miss = [json.loads(d) for (d,) in e.ledger.db.execute("SELECT detail FROM events WHERE kind='PAPER_MISSED'")]
    assert [m["decided_t"] for m in miss] == [360.0]          # s1 was filled; only s2 is voided
    b = ss.performance(e.ledger)["books"]["S2_MOMENTUM_LAG"]
    assert (b["spike_scored"], b["spikes"], b["spike_unscored"], b["spike_accuracy"]) == (1, 1, 1, 1.0)
    assert (b["signals"], b["filled"], b["missed"]) == (2, 1, 1)
    e3 = ss.Engine(e.ledger)
    e3.restore(OPEN + 500)                                    # a second restart adds nothing new
    assert e.ledger.db.execute("SELECT COUNT(*) FROM events WHERE kind='SIGNAL_OUTCOME'").fetchone()[0] == 2
    assert e.ledger.db.execute("SELECT COUNT(*) FROM events WHERE kind='PAPER_MISSED'").fetchone()[0] == 1


def test_performance_never_mixes_strategy_versions(tmp_path):
    e = engine(tmp_path)
    e.ledger.add(OPEN, "PAPER_EXIT", "S1_DV_EDGE", "M", net=-0.5)                              # legacy, no version
    e.ledger.add(OPEN, "PAPER_EXIT", "S1_DV_EDGE", "M", net=0.05, version=ss.STRATEGY_VERSION)
    books = ss.performance(e.ledger)["books"]
    assert books["S1_DV_EDGE"]["closed"] == 1 and books["S1_DV_EDGE"]["net"] == pytest.approx(0.05)
    old = books["S1_DV_EDGE [old provisional-2026-11-29]"]
    assert old["closed"] == 1 and old["net"] == pytest.approx(-0.5)
    assert ss.performance(e.ledger)["overall_rule_books"]["completed"] == 1


def _tp_model():
    feats = ["ask"]
    m = {"features": feats, "mu": [0.5], "sd": [0.1], "coef": [1.0, 0.0], "intercept": -1.0, "train_base_rate": 0.25}
    return {"models": {h: dict(m) for h in ss.TP_HORIZONS}}


def test_scalp2p_predicts_on_grid_once_and_labels_causally(tmp_path):
    e = engine(tmp_path)
    e.tp_model, e.tp_sha = _tp_model(), "test"
    # quotes: UP ask 0.50 until t=40, then UP bid jumps to 0.62 (net +0.08 >= +0.05 target) at t=50
    feed(e, 0, 120, lambda t: 0.48 if t < 50 else 0.62, lambda t: 100000 + (t % 20) * 3)
    preds = e.ledger.db.execute("SELECT id, side, detail FROM events WHERE kind='TARGET_PREDICTION'").fetchall()
    grids = sorted({(json.loads(d)["grid_t"], s_) for _, s_, d in preds})
    assert [g for g, s_ in grids if s_ == "UP"] == [15.0, 30.0, 45.0, 60.0, 75.0, 90.0, 105.0, 120.0]
    out = {json.loads(d)["prediction_id"]: json.loads(d) for (d,) in
           e.ledger.db.execute("SELECT detail FROM events WHERE kind='TARGET_PREDICTION_OUTCOME'")}
    up15 = next(i for i, s_, d in preds if s_ == "UP" and json.loads(d)["grid_t"] == 15.0)
    assert out[up15]["status"] == "labelled" and out[up15]["hits"]["30"] is False   # t=17 fill, 30 s deadline at 47
    assert out[up15]["hits"]["60"] is True                                         # +8c net at t=50 within 60 s
    m = ss.tp_metrics(e.ledger)
    assert m["predictions"] == len(preds) and m["horizons"]["60"]["labelled"] >= 1
    assert sum(m["by_status"].values()) + m["awaiting_label"] == m["predictions"]


def test_scalp2p_unfilled_and_restart_are_counted_not_dropped(tmp_path):
    e = engine(tmp_path)
    e.tp_model, e.tp_sha = _tp_model(), "test"
    feed(e, 0, 16, lambda t: 0.48, lambda t: 100000 + (t % 20) * 3)       # predictions at t=15
    feed(e, 18, 18, lambda t: 0.55, lambda t: 100000)                     # ask jumps to 0.57 > 0.50 -> unfilled
    st = [json.loads(d)["status"] for (d,) in e.ledger.db.execute(
        "SELECT detail FROM events WHERE kind='TARGET_PREDICTION_OUTCOME'")]
    assert st.count("unfilled") >= 1
    feed(e, 20, 31, lambda t: 0.48, lambda t: 100000 + (t % 20) * 3)       # new predictions at t=30, then restart
    e2 = ss.Engine(e.ledger)
    e2.restore(OPEN + 32)
    m = ss.tp_metrics(e.ledger)
    assert m["awaiting_label"] == 0 and m["by_status"].get("unscored_restart", 0) >= 1
    e2.tp_model, e2.tp_sha = _tp_model(), "test"
    e2.new_market(e.market, OPEN + 32)
    feed(e2, 32, 34, lambda _: .48, lambda _: 100000)
    assert ss.tp_metrics(e.ledger)["predictions"] == m["predictions"]


def test_scalp2p_target_trigger_does_not_count_when_the_sell_price_collapses(tmp_path):
    e = engine(tmp_path)
    e.tp_model, e.tp_sha = _tp_model(), "test"
    feed(e, 0, 80, lambda t: .70 if t == 24 else .49 if t > 24 else .48, lambda _: 100000)
    pid = next(i for i, d in e.ledger.db.execute(
        "SELECT id, detail FROM events WHERE kind='TARGET_PREDICTION' AND side='UP'")
        if json.loads(d)["grid_t"] == 15)
    out = next(json.loads(d) for (d,) in e.ledger.db.execute(
        "SELECT detail FROM events WHERE kind='TARGET_PREDICTION_OUTCOME'") if json.loads(d)["prediction_id"] == pid)
    assert out["hits"] == dict.fromkeys(ss.TP_HORIZONS, False)
    assert out["label_version"] == ss.TP_LABEL_VERSION


def test_scalp2p_rejects_unpinned_models_and_duplicate_labels(tmp_path):
    bad_model = tmp_path / "model.json"
    bad_model.write_text(json.dumps(_tp_model()))
    assert ss.load_tp_model(bad_model) == (None, None)
    ledger = ss.Ledger(tmp_path / "ledger.sqlite3")
    version = ss.TP_LABEL_VERSION
    ledger.add(OPEN, "TARGET_PREDICTION", "SCALP2P", "OLD", "UP", p={"30": .9})
    pid = ledger.add(OPEN, "TARGET_PREDICTION", "SCALP2P", "NEW", "UP", p={"30": .6}, label_version=version)
    for ticker in ("NOT-NEW", "NEW", "NEW"):
        ledger.add(OPEN + 2, "TARGET_PREDICTION_OUTCOME", "SCALP2P", ticker, "UP", prediction_id=pid,
                   status="labelled", filled=True, hits={"30": True}, label_version=version)
    scores = ss.tp_metrics(ledger)
    assert scores["predictions"] == 1 and scores["awaiting_label"] == 0 and scores["duplicate_outcomes"] == 1
    assert scores["other_label_version_predictions"] == 1 and scores["horizons"]["30"]["labelled"] == 1


def test_tp_metrics_auc_and_brier():
    import tempfile
    led = ss.Ledger(Path(tempfile.mkdtemp()) / "l.sqlite3")
    for p_, hit in ((0.9, True), (0.8, True), (0.3, False), (0.2, False), (0.7, False)):
        i = led.add(OPEN, "TARGET_PREDICTION", "SCALP2P", "M", "UP", p={"30": p_}, train_base_rate={"30": 0.4})
        led.add(OPEN, "TARGET_PREDICTION_OUTCOME", "SCALP2P", "M", "UP", prediction_id=i, status="labelled",
                filled=True, hits={"30": hit})
    h = ss.tp_metrics(led)["horizons"]["30"]
    assert h["labelled"] == 5 and h["auc"] == pytest.approx(1.0)
    assert h["brier"] == pytest.approx((0.01 + 0.04 + 0.09 + 0.04 + 0.49) / 5)
    assert h["brier_train_base_rate"] == pytest.approx((0.36 + 0.36 + 0.16 + 0.16 + 0.16) / 5)
    assert sum(b["n"] for b in h["calibration_deciles"]) == 5
    assert h["meets_study_minimum"] is False


def test_manual_buy_records_actual_fill_time_inside_the_market(tmp_path):
    e = engine(tmp_path)
    feed(e, 0, 150, lambda t: 0.48, lambda t: 100000 + (t % 20) * 3)
    iso_fill = ss.iso(OPEN + 100)
    pid = e.manual_buy({"side": "UP", "price": 0.5, "qty": 2, "filled_at": iso_fill}, OPEN + 150)
    d = json.loads(e.ledger.db.execute("SELECT detail FROM events WHERE id=?", (pid,)).fetchone()[0])
    assert d["filled_at"] == iso_fill and d["opened_t"] == pytest.approx(100) and e.positions[pid].opened_t == 100
    with pytest.raises(ValueError):
        e.manual_buy({"side": "UP", "price": 0.5, "qty": 1, "filled_at": ss.iso(OPEN + 200)}, OPEN + 150)   # future
    with pytest.raises(ValueError):
        e.manual_buy({"side": "UP", "price": 0.5, "qty": 1, "filled_at": ss.iso(OPEN - 60)}, OPEN + 150)    # before open
    with pytest.raises(ValueError):
        e.manual_buy({"side": "UP", "price": 0.5, "qty": 1, "filled_at": "noon"}, OPEN + 150)


def test_status_exposes_quote_age(tmp_path):
    e = engine(tmp_path)
    v = feed(e, 0, 20, lambda t: 0.48, lambda t: 100000)[-1]
    assert v["quote_age_s"] is not None and 0 <= v["quote_age_s"] <= 1


def test_buy_preview_expires_five_seconds_after_the_signal(tmp_path, monkeypatch):
    monkeypatch.setattr(ss, "VALIDATION", {"status": "SUPPORTED", "p_target": 0.4, "ci": (0.3, 0.5), "n": 100,
                                           "net_per_contract": 0.01, "label": "test"})
    e = engine(tmp_path)
    ref = lambda t: 100000 + (t % 20) * 3 + (400 if t >= 200 else 0)
    feed(e, 0, 260, lambda t: 0.48, ref)
    sig = e.ledger.db.execute("SELECT ts FROM events WHERE kind='PAPER_SIGNAL' AND book LIKE 'S%' AND book NOT IN ('S0_CONTROL', 'S0_PT3', 'S1_PT3') "
                              "ORDER BY id LIMIT 1").fetchone()
    txt = next(p["text"] for p in e.previews if "ACTION: BUY" in p["text"])
    exp = ss.datetime.fromtimestamp(sig[0] + ss.SIGNAL_EXPIRY_S, ss.timezone.utc).strftime("%H:%M:%S UTC")
    assert f"Signal expiry: {exp}" in txt and ss.SIGNAL_EXPIRY_S == 5.0


def test_final5_counts_only_verified_direction_and_real_wait_on_same_mid_cohort():
    ticker = "KXBTC15M-26NOV301530-30"
    up = "KXBTC15M-26NOV301545-45"
    conflict = "KXBTC15M-26NOV301600-00"
    stale = "KXBTC15M-26NOV301615-15"
    bad = "KXBTC15M-26NOV301630-30"

    def row(tk, direction, cached, mid, fair, *, quote_t=601):
        start = ss.market_close_ts(tk) - 900
        bid = None if mid is None else mid - .01
        ask = None if mid is None else mid + .01
        return (tk, start + 602, direction, cached, mid, fair, bid, ask,
                json.dumps(dict(t=602, opens_at=start, quote_received_at=start + quote_t)))

    evidence = [
        row(ticker, "WAIT", "UP", None, None),
        row(up, "UP", "UP", .65, .45),
        row(conflict, "UP", "UP", .63, .58),
        row(stale, "UP", "UP", .63, .57, quote_t=599),
        row(bad, "DOWN", "DOWN", .65, .44),
    ]
    metrics = ss.final5_metrics(evidence, official={
        ticker: "UP", up: "UP", conflict: "DOWN", stale: "UP", bad: "DOWN",
    })
    assert (metrics["scored_markets"], metrics["calls"], metrics["correct"], metrics["wait"]) == (2, 1, 1, 1)
    assert metrics["invalid_forecast"] == metrics["excluded_timing"] == metrics["outcome_conflicts"] == 1
    assert metrics["paired"]["n"] == 1
    assert metrics["paired"]["brier_mid"] == pytest.approx(.35**2)
    assert metrics["paired"]["brier_fair"] == pytest.approx(.55**2)
    assert metrics["paired"]["mid_accuracy"] == 1 and metrics["paired"]["fair_accuracy"] == 0


def test_final5_official_mirror_rejects_premature_wrong_contract_and_conflicting_outcomes(tmp_path, monkeypatch):
    import sqlite3
    from datetime import datetime, timezone

    e = engine(tmp_path)
    source = tmp_path / "official.sqlite3"
    valid = "KXBTC15M-26NOV301530-30"
    conflict = "KXBTC15M-26NOV301545-45"
    premature = "KXBTC15M-26NOV301600-00"
    wrong_open = "KXBTC15M-26NOV301615-15"
    stamp = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()
    with sqlite3.connect(source) as db:
        db.executescript("CREATE TABLE outcomes7(ticker,opens_at,outcome,seen_at);"
                         "CREATE TABLE official_outcome_conflicts(ticker);")
        for ticker in (valid, conflict, premature, wrong_open):
            close = ss.market_close_ts(ticker)
            db.execute("INSERT INTO outcomes7 VALUES(?,?,?,?)",
                       (ticker, stamp(close - (840 if ticker == wrong_open else 900)), "UP",
                        stamp(close - 1 if ticker == premature else close + 1)))
        db.execute("INSERT INTO official_outcome_conflicts VALUES(?)", (conflict,))
    e.ledger.db.execute("INSERT INTO final5(ticker,outcome) VALUES(?,?)", (conflict, "UP"))
    e.ledger.db.commit()
    monkeypatch.setattr(ss, "ALERTS", source)
    monkeypatch.setattr(ss, "now_ts", lambda: ss.market_close_ts(wrong_open) + 10)
    assert ss.score_final5(e.ledger) == {valid: "UP"}
    assert e.ledger.db.execute("SELECT outcome FROM final5 WHERE ticker=?", (conflict,)).fetchone() == ("UP",)
    assert e.ledger.db.execute("SELECT ticker FROM final5_outcome_conflicts").fetchone() == (conflict,)


def test_independent_final5_audit_is_read_only_and_excludes_outcomes_after_cutoff(tmp_path):
    import sqlite3
    from datetime import datetime, timezone
    from audit_scalp_final5 import audit

    e = engine(tmp_path)
    ticker = "KXBTC15M-26NOV301530-30"
    close = ss.market_close_ts(ticker)
    start = close - 900
    e.ledger.db.execute("INSERT INTO final5(ticker,ts,forecast,p_up_kalshi,up_bid,up_ask,detail) VALUES(?,?,?,?,?,?,?)",
                        (ticker, start + 601, "UP", .65, .64, .66,
                         json.dumps(dict(t=601, opens_at=start, quote_received_at=start + 600))))
    e.ledger.db.commit()
    source = tmp_path / "official.sqlite3"
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE outcomes7(ticker,opens_at,outcome,seen_at)")
        db.execute("INSERT INTO outcomes7 VALUES(?,?,?,?)",
                   (ticker, datetime.fromtimestamp(start, timezone.utc).isoformat(), "UP",
                    datetime.fromtimestamp(close + 10, timezone.utc).isoformat()))
    ledger = tmp_path / "l.sqlite3"
    assert audit(ledger, source, close)["unresolved"] == 1
    assert audit(ledger, source, close + 11)["correct"] == 1
    assert e.ledger.db.execute("SELECT outcome FROM final5").fetchone() == (None,)


def test_official_audit_does_not_apply_conflict_learned_after_cutoff():
    import sqlite3

    ticker = "KXBTC15M-26NOV301530-30"
    close = ss.market_close_ts(ticker)
    with sqlite3.connect(":memory:") as db:
        db.executescript("CREATE TABLE outcomes7(ticker,opens_at,outcome,seen_at);"
                         "CREATE TABLE official_outcome_conflicts(ticker,seen_at);")
        db.execute("INSERT INTO outcomes7 VALUES(?,?,?,?)", (ticker, ss.iso(close - 900), "UP", ss.iso(close + 5)))
        db.execute("INSERT INTO official_outcome_conflicts VALUES(?,?)", (ticker, ss.iso(close + 30)))
        assert ss.official_outcomes(db, close + 10) == ({ticker: "UP"}, set())
        assert ss.official_outcomes(db, close + 31) == ({}, {ticker})
def test_scalp3_pt_arms_match_the_preregistration_and_stay_silent(tmp_path, monkeypatch):
    reg = json.load(open(Path(__file__).resolve().parents[1] / "research_artifacts/scalp3/prereg_s1_profit_take.json"))
    arm = ss.STRATEGIES["S1_PT3"]
    assert reg["arm"]["name"] == "S1_PT3" and list(arm["exit"]) == reg["arm"]["exit"]
    assert (arm["rule"], arm["param"]) == (ss.STRATEGIES["S1_DV_EDGE"]["rule"], ss.STRATEGIES["S1_DV_EDGE"]["param"])
    assert ss.STRATEGIES["S0_PT3"]["rule"] == "S0_CONTROL" and ss.STRATEGIES["S0_PT3"]["exit"] == arm["exit"]
    assert not set(ss.RESEARCH_BOOKS) & set(ss.SIGNAL_BOOKS)
    for book in ("S1_DV_EDGE", "S1_PT3"):   # an S1 entry that the test can trigger
        monkeypatch.setitem(ss.STRATEGIES, book, dict(ss.STRATEGIES[book], param=0.05))
    e = engine(tmp_path)
    queued = []
    e.outbox = type("Stub", (), {"invalidate_position": lambda self, *a: None})()
    monkeypatch.setattr(e, "notify", lambda ts, kind, key, text, **kw: queued.append((kind, kw.get("book"))) or True)
    ref = lambda t: 100000 + (t % 20) * 3 + (150 if t >= 200 else 0)
    feed(e, 0, 400, lambda t: 0.48 if t < 240 else 0.60, ref)
    sig = lambda b: [json.loads(r[4])["t"] for r in kinds(e, "PAPER_SIGNAL") if r[0] == b]
    assert sig("S1_PT3") and sig("S1_PT3")[0] == sig("S1_DV_EDGE")[0]          # identical first entry
    assert len(set(map(lambda t: int(t // 60), sig("S0_PT3")))) == len(sig("S0_PT3")) > 1   # own 1/min cadence
    assert sig("S0_PT3")[0] == sig("S0_CONTROL")[0]       # same first entry; exits differ, so later gates may differ
    assert all("PT3" not in str(b) for _, b in queued)                       # research arms never notify
    perf = ss.performance(e.ledger)
    assert perf["overall_rule_books"]["completed"] == sum(perf["books"].get(b, {}).get("closed", 0) for b in ss.SIGNAL_BOOKS)


def test_final5_tolerates_a_slow_quote_and_records_wait_when_none_arrives(tmp_path):
    e = engine(tmp_path)
    feed(e, 540, 596, lambda t: 0.10, lambda t: 99800 + (t % 20) * 3)
    e.add_row(OPEN + 599.5, quote(0.10, 0.12), 99800, OPEN + 599.0)   # quote observed 1 s before 10:00
    e.step(OPEN + 607.0)                                                # slow poll: first step 7 s after 10:00
    row = e.ledger.db.execute("SELECT forecast, detail FROM final5").fetchone()
    assert row[0] == "DOWN" and json.loads(row[1])["unavailable_at_cutoff"] is False
    e2 = engine(tmp_path / "b") if (tmp_path / "b").mkdir() is None else None
    feed(e2, 540, 590, lambda t: 0.10, lambda t: 99800 + (t % 20) * 3)  # feed stops before minute 10
    e2.step(OPEN + 612.0)
    row = e2.ledger.db.execute("SELECT forecast, detail FROM final5").fetchone()
    assert row[0] == "WAIT" and json.loads(row[1])["unavailable_at_cutoff"] is True


def _no_clock(p):
    p = json.loads(json.dumps(p))
    p["target_hit_prediction"].pop("computed_at", None)
    return p


def test_incremental_performance_equals_a_fresh_full_recomputation(tmp_path, monkeypatch):
    monkeypatch.setattr(ss, "TP_METRICS_EVERY_S", 0.0)
    e = engine(tmp_path)
    v = ss.STRATEGY_VERSION
    e.ledger.add(OPEN + 50, "PAPER_SIGNAL", "S1_DV_EDGE", "A", version=v)
    fid = e.ledger.add(OPEN + 51, "PAPER_FILL", "S1_DV_EDGE", "A", version=v, decided_t=400, fill_delay=2)
    e.ledger.add(OPEN + 90, "PAPER_EXIT", "S1_DV_EDGE", "A", net=0.04, position_id=fid, entry=.4, version=v)
    e.ledger.add(OPEN + 95, "TARGET_PREDICTION", "S1_DV_EDGE", "A", label_version=ss.TP_LABEL_VERSION, p={})
    warm = ss.ReadOnlyLedger(e.ledger.path)
    first = ss.performance(warm)                                       # fills the cache
    e.ledger.add(OPEN + 60, "PAPER_EXIT", "S1_DV_EDGE", "B", net=-0.30, entry=.8, version=v)   # earlier ts, later id
    e.ledger.add(OPEN + 99, "PAPER_EXIT", "S1_DV_EDGE", "C", net=0.10, entry=.5, version=v)
    e.ledger.add(OPEN + 99, "DATA_DEFECT", "system", "C", books=["S1_DV_EDGE"], reason="test")  # excludes earlier row
    e.ledger.add(OPEN + 100, "TARGET_PREDICTION_OUTCOME", "S1_DV_EDGE", "A", prediction_id=1,
                 label_version=ss.TP_LABEL_VERSION)
    again = ss.performance(warm)
    fresh = ss.performance(ss.ReadOnlyLedger(e.ledger.path))
    assert _no_clock(again) == _no_clock(fresh) and _no_clock(again) != _no_clock(first)
    assert again["books"]["S1_DV_EDGE"]["closed"] == 2 and again["excluded_for_data_defects"] == ["S1_DV_EDGE C"]
    assert warm._parsed_cache["perf"]["last_id"] >= fid


def test_cache_fill_reads_in_bounded_chunks_and_keeps_only_scored_fields(tmp_path, monkeypatch):
    monkeypatch.setattr(ss, "CACHE_CHUNK", 3)
    monkeypatch.setattr(ss, "CACHE_CHUNK_PAUSE_S", 0.0)
    monkeypatch.setattr(ss, "TP_METRICS_EVERY_S", 0.0)
    e = engine(tmp_path)
    v = ss.STRATEGY_VERSION
    for k in range(8):
        e.ledger.add(OPEN + k, "PAPER_EXIT", "S1_DV_EDGE", f"T{k}", net=0.01 * (k - 4), entry=.5, version=v,
                     big_unused_blob="x" * 1000)
        e.ledger.add(OPEN + k, "TARGET_PREDICTION", "S1_DV_EDGE", f"T{k}", label_version=ss.TP_LABEL_VERSION,
                     p={"30": .6, "999": .1}, features=list(range(50)))
    warm = ss.ReadOnlyLedger(e.ledger.path)
    got = ss.performance(warm)
    assert _no_clock(got) == _no_clock(ss.performance(ss.ReadOnlyLedger(e.ledger.path)))
    assert got["books"]["S1_DV_EDGE"]["closed"] == 8
    cached = warm._parsed_cache
    assert all("big_unused_blob" not in r[5] for r in cached["perf"]["rows"])
    assert all(set(p[2]) == {"label_version", "p", "train_base_rate"} and set(p[2]["p"]) == {"30"}
               for p in cached["tp"]["preds"].values())


def test_tp_metrics_research_panel_is_recomputed_at_most_every_ten_minutes(tmp_path, monkeypatch):
    clock = [OPEN + 1000.0]
    monkeypatch.setattr(ss, "now_ts", lambda: clock[0])
    e = engine(tmp_path)
    e.ledger.add(OPEN, "TARGET_PREDICTION", "S1_DV_EDGE", "A", label_version=ss.TP_LABEL_VERSION, p={"30": .6})
    ro = ss.ReadOnlyLedger(e.ledger.path)
    first = ss.tp_metrics(ro)
    e.ledger.add(OPEN + 1, "TARGET_PREDICTION", "S1_DV_EDGE", "B", label_version=ss.TP_LABEL_VERSION, p={"30": .6})
    clock[0] += 60
    assert ss.tp_metrics(ro) == first                       # within 10 minutes: previous result, labelled
    clock[0] += ss.TP_METRICS_EVERY_S
    later = ss.tp_metrics(ro)
    assert later["predictions"] == first["predictions"] + 1 and later["computed_at"] != first["computed_at"]


def test_official_outcomes_never_holds_the_alert_db_open_while_iterating(tmp_path, monkeypatch):
    import sqlite3 as sq
    path = tmp_path / "sent.sqlite3"
    w = sq.connect(path)
    w.execute("CREATE TABLE outcomes7(ticker TEXT PRIMARY KEY, opens_at TEXT, outcome TEXT, seen_at TEXT)")
    w.execute("CREATE TABLE official_outcome_conflicts(ticker TEXT PRIMARY KEY, original TEXT, conflicting TEXT, seen_at TEXT)")
    for k in range(3):
        w.execute("INSERT INTO outcomes7 VALUES(?,?,?,?)", (f"T{k}", "2026-12-01T00:00:00+00:00", "UP", "2026-12-01T00:20:00+00:00"))
    w.commit()
    w.close()
    real = ss.market_close_ts

    def probe(ticker):                                    # the live alert service writes during the loop
        x = sq.connect(path, timeout=0)
        x.execute("CREATE TABLE IF NOT EXISTS probe(v)")
        x.execute("INSERT INTO probe VALUES(1)")
        x.commit()
        x.close()
        return real(ticker)

    monkeypatch.setattr(ss, "market_close_ts", probe)
    ro = sq.connect(f"file:{path}?mode=ro", uri=True)
    ss.official_outcomes(ro, 1.9e9)


def test_high_water_cursor_never_skips_rows_written_between_chunks(tmp_path, monkeypatch):
    led = ss.Ledger(tmp_path / "l.sqlite3")
    for k in range(7):
        led.add(1.0 + k, "PAPER_SIGNAL", "B", "T", "UP", 1, 0.5)
    led.add(9.0, "START", "system")                              # other kinds advance the high-water mark
    monkeypatch.setattr(ss, "CACHE_CHUNK", 3)
    monkeypatch.setattr(ss, "CACHE_CHUNK_PAUSE_S", 0)
    real_sleep, added = ss.time.sleep, []

    def write_during_pause(s):                                   # a row of the scanned kind lands mid-fill
        if not added:
            added.append(led.add(20.0, "PAPER_SIGNAL", "B", "T", "UP", 1, 0.5))
        real_sleep(0)

    monkeypatch.setattr(ss.time, "sleep", write_during_pause)
    cache = {"last_id": 0}
    first = ss._new_rows(led, cache, "'PAPER_SIGNAL'", "id")
    assert len(first) == 7 and cache["last_id"] == 8               # bounded by the high water read first
    second = ss._new_rows(led, cache, "'PAPER_SIGNAL'", "id")
    assert [r[0] for r in second] == added                        # the late row is read next time, never skipped


def _bidshadow2_registration(tmp_path, monkeypatch):
    import hashlib
    from scripts import scalp_bidshadow as v1, scalp_bidshadow_study as adapter, scalp_bidshadow_v2 as v2
    monkeypatch.setattr(adapter, "EARLIEST_OPEN", 0)
    art = {"schema": "sledgehammer.shadow.v1", "mode": "shadow_only", "delay": 5, "targets": {},
           "bids": {"120": {q: {"kind": "anchored_change", "fallback": f, "buckets": {"0|0": -0.08}}
                            for q, f in (("0.1", -0.25), ("0.5", -0.01), ("0.9", 0.18))}}}
    artifact = tmp_path / "artifact.json"
    artifact.write_bytes(json.dumps(art).encode())

    def digest(path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({
        "schema": "bidshadow2-study.v1", "mode": "shadow_only", "registered_at": "1970-01-01T00:00:01Z",
        "start": "1970-01-01T00:15:00Z", "end": "1970-01-01T00:30:00Z", "artifact_sha256": digest(artifact),
        "protected_windows": {"earlier": ["1970-01-01T00:00:00Z", "1970-01-01T00:15:00Z"]},
        "code_sha256": {k: digest(m.__file__) for k, m in (("adapter", adapter), ("recorder", v2), ("bid_logic", v1))}}))
    return plan, digest(plan), artifact


@pytest.mark.skipif(sys.platform == "win32", reason="private-directory mode check is POSIX-only")
def test_bidshadow2_hook_arms_only_with_exact_registration(tmp_path, monkeypatch):
    plan, sha, artifact = _bidshadow2_registration(tmp_path, monkeypatch)
    study, status = ss.start_bidshadow2(plan, sha, tmp_path / "private", artifact)
    assert status == "ARMED" and study is not None and (tmp_path / "private").stat().st_mode & 0o077 == 0
    study.step(800., {"ticker": "KXBTC15M-TEST", "opens": 900.}, None, False)   # before its start: nothing recorded
    assert not study.ledger.exists()
    e = engine(tmp_path)
    e.bidshadow2, e.bidshadow2_status = study, status
    assert ss.bidshadow2_summary(e)["status"] == "ARMED" and ss.bidshadow2_summary(e)["pending"] is None
    bad, why = ss.start_bidshadow2(plan, "0" * 64, tmp_path / "private2", artifact)
    assert bad is None and why.startswith("DISABLED") and "digest mismatch" in why


def test_bidshadow2_hook_fails_closed_without_registration(tmp_path):
    study, status = ss.start_bidshadow2(tmp_path / "missing.json", ss.BIDSHADOW2_SHA, tmp_path / "p", tmp_path / "a.json")
    assert study is None and status.startswith("DISABLED")
    e = engine(tmp_path)
    assert ss.bidshadow2_summary(e)["status"] == "NOT STARTED"


def test_registered_bidshadow2_plan_pins_current_code():
    import hashlib
    root = Path(__file__).resolve().parents[1]
    raw = (root / "research_artifacts/bidshadow2/bidshadow2-study-20261212.json").read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(raw).hexdigest() == ss.BIDSHADOW2_SHA
    spec = json.loads(raw)
    for key, name in (("adapter", "scalp_bidshadow_study.py"), ("recorder", "scalp_bidshadow_v2.py"),
                      ("bid_logic", "scalp_bidshadow.py")):
        code = (root / "scripts" / name).read_bytes().replace(b"\r\n", b"\n")
        assert hashlib.sha256(code).hexdigest() == spec["code_sha256"][key], name
