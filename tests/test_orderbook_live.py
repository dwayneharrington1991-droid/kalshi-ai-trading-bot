"""Live order-book logic: ordering, quantities, cumulative depth, walls, checksum, sequence gaps, duplicates, staleness."""
import time
import zlib
from decimal import Decimal as D

from src.signals_display import orderbook_live as ob


def _book(bids, asks, depth=None):
    b = ob.Book("test", depth=depth)
    for p, q in bids: b.apply("bid", D(p), D(q))
    for p, q in asks: b.apply("ask", D(p), D(q))
    b.status, b.last_event, b.last_receipt = "OK", time.time(), time.time()
    return b


def test_ladder_ordering_quantities_and_cumulative_depth():
    b = _book([("100.0", "1"), ("99.5", "2"), ("99.0", "0.5")], [("100.5", "1.5"), ("101.0", "1"), ("102.0", "4")])
    v, _ = ob.depth_view(b)
    assert [x[0] for x in v["bids"]] == [100.0, 99.5, 99.0] and [x[0] for x in v["asks"]] == [100.5, 101.0, 102.0]
    assert [x[2] for x in v["bids"]] == [1.0, 3.0, 3.5] and [x[2] for x in v["asks"]] == [1.5, 2.5, 6.5]
    assert v["spread"] == 0.5 and v["mid"] == 100.25 and v["status"] == "LIVE"


def test_zero_size_removes_level_and_depth_truncates():
    b = _book([("100", "1"), ("99", "1"), ("98", "1")], [("101", "1")], depth=2)
    b.apply("bid", D("99"), D("0")); b.truncate()
    assert sorted(b.bids) == [D("98"), D("100")]
    b.apply("bid", D("97"), D("1")); b.apply("bid", D("96"), D("1")); b.truncate()
    assert sorted(b.bids) == [D("98"), D("100")]


def test_walls_and_wall_events_with_trade_consumption():
    bids = [(f"{100 - i}", "1") for i in range(10)] + [("89", "10")]
    asks = [(f"{101 + i}", "1") for i in range(10)] + [("112", "8")]
    b = _book(bids, asks)
    v, walls = ob.depth_view(b, prev_walls={})
    assert {w["price"] for w in v["walls"]} == {89.0, 112.0} and all(e["event"] == "NEW" for e in v["wall_events"])
    flow = ob.TradeFlow(); now = time.time()
    flow.add(now, "sell", 9.0, 89.0, trade_id="t1")                       # sellers hit the 89 bid wall
    b.apply("bid", D("89"), D("0")); b.apply("ask", D("112"), D("0"))     # ask wall pulled without trades
    v2, _ = ob.depth_view(b, now=now, prev_walls=walls, recent_trades=flow)
    gone = {e["wall"]: e["classification"] for e in v2["wall_events"] if e["event"] == "GONE"}
    assert gone["bid:89"] == "MATCHING EXECUTIONS OBSERVED"
    assert gone["ask:112"] == "NO MATCHING EXECUTIONS OBSERVED"


def test_future_wrong_side_or_nearby_trades_do_not_corroborate_wall_changes():
    book = _book([(str(100 - i), "1") for i in range(10)] + [("89", "10")], [("101", "1")])
    _, walls = ob.depth_view(book)
    book.apply("bid", D("89"), D("0"))
    flow = ob.TradeFlow()
    now = time.time()
    assert flow.add(now, "buy", 3, 89, "wrong-side")
    assert flow.add(now, "sell", 3, 89.01, "nearby")
    assert flow.add(now + 1, "sell", 3, 89, "future")
    assert not flow.add(now, "unknown", 3, 89, "bad-side")
    assert flow.windows(now)["1s"]["sell_btc"] == 3
    view, _ = ob.depth_view(book, now, walls, flow)
    assert view["wall_events"][0]["matching_trade_btc"] == 0


def test_kraken_checksum_matches_reference_construction():
    b = _book([("60000.1", "0.5"), ("60000.0", "1.25")], [("60000.2", "0.01"), ("60000.5", "2")])
    s = "600002" + "1000000" + "600005" + "200000000" + "600001" + "50000000" + "600000" + "125000000"
    assert ob.kraken_checksum(b) == zlib.crc32(s.encode()) & 0xFFFFFFFF


def test_sequence_gap_detected():
    s = ob.SequenceTracker()
    assert s.ok(10) and s.ok(11) and not s.ok(13) and s.ok(14)


def test_duplicate_trades_ignored_and_cvd_windows():
    f = ob.TradeFlow(); now = time.time()
    assert f.add(now - 2, "buy", 2.0, 100.0, "a") and not f.add(now - 2, "buy", 2.0, 100.0, "a")
    f.add(now - 0.5, "sell", 0.5, 100.0, "b"); f.add(now - 100, "sell", 1.0, 100.0, "c")
    w = f.windows(now)
    assert w["1s"]["sell_btc"] == 0.5 and w["5s"]["buy_btc"] == 2.0 and w["300s"]["trades"] == 3
    assert f.cvd == 0.5 and w["5s"]["large_trades"] == 1


def test_collector_requires_exchange_clock_recognized_side_and_trade_id():
    from scripts.orderbook_service import record_trade, ts

    flow = ob.TradeFlow()
    cutoff = ts("2026-11-19T00:00:01Z")
    assert not record_trade(flow, None, "sell", 1, 100, "x", cutoff)
    assert not record_trade(flow, "2026-11-19T00:00:00", "sell", 1, 100, "x", cutoff)
    assert not record_trade(flow, "2026-11-19T00:00:02Z", "sell", 1, 100, "x", cutoff)
    assert not record_trade(flow, "2026-11-19T00:00:00Z", None, 1, 100, "x", cutoff)
    assert not record_trade(flow, "2026-11-19T00:00:00Z", "sell", 1, 100, None, cutoff)
    assert record_trade(flow, "2026-11-19T00:00:00.900000001Z", "sell", 1, 100, "x", cutoff)
    assert flow.cvd == -1 and flow.windows(cutoff)["1s"]["trades"] == 1


def test_stale_crossed_and_resync_books_are_never_live():
    b = _book([("100", "1")], [("101", "1")])
    assert b.freshness() == "LIVE"
    b.last_event = time.time() - ob.STALE_S - 1
    assert b.freshness() == "STALE"
    c = _book([("102", "1")], [("101", "1")])
    assert c.freshness() == "RESYNC"                                      # crossed book = corrupt
    c.reset("RESYNC")
    assert ob.depth_view(c)[0]["status"] == "RESYNC"


def test_pressure_label_is_descriptive_and_needs_live_book():
    b = _book([("100", "5")], [("100.1", "1")])
    v, _ = ob.depth_view(b)
    assert ob.pressure(v, {"60s": {"imbalance": 0.5}})["label"] == "BUY"
    assert ob.pressure(v, {"60s": {"imbalance": -0.5}})["label"] == "MIXED"
    assert ob.pressure({"status": "STALE"}, {})["label"] == "UNAVAILABLE"


def test_only_the_largest_walls_are_flagged():
    bids = [(f"{100 - i}", "1") for i in range(15)] + [("84", "6"), ("83", "7"), ("82", "8"), ("81", "9")]
    v, _ = ob.depth_view(_book(bids, [("101", "1"), ("102", "1")]))
    assert sorted(w["price"] for w in v["walls"] if w["side"] == "bid") == [81.0, 82.0, 83.0]   # 84 (6 BTC) not top 3


def test_api_body_marks_old_snapshot_stale(tmp_path):
    import json
    f = tmp_path / "ob.json"
    f.write_text(json.dumps({"generated_at": 1000.0, "venues": {"kraken": {"status": "LIVE"}}}))
    stale = json.loads(ob.latest_body(f, now=1010.0))
    assert stale["status"] == "STALE" and stale["venues"]["kraken"]["status"] == "STALE"
    assert json.loads(ob.latest_body(f, now=1001.0))["venues"]["kraken"]["status"] == "LIVE"
    assert json.loads(ob.latest_body(f, now=999.0))["status"] == "UNAVAILABLE"
    assert json.loads(ob.latest_body(tmp_path / "none.json"))["status"] == "UNAVAILABLE"


def test_trade_windows_report_coverage_and_never_pass_off_gaps_as_quiet():
    from src.signals_display import orderbook_live as obl
    f = obl.TradeFlow()
    t0 = 1_000_000.0
    w = f.windows(t0)
    assert all(v["coverage"] == "UNAVAILABLE" for v in w.values())          # nothing subscribed yet
    f.start_coverage(t0)
    f.add(t0 + 1, "buy", 0.5, 60000.0, "a")
    f.add(t0 + 2, "sell", 0.2, 60000.0, "b")
    f.add(t0 + 2, "sell", 0.2, 60000.0, "b")                                # duplicate id ignored
    w = f.windows(t0 + 20)
    assert w["15s"]["coverage"] == "COMPLETE" and w["60s"]["coverage"] == "PARTIAL" and w["60s"]["covered_s"] == 20.0
    assert w["60s"]["buy_btc"] == 0.5 and w["60s"]["sell_btc"] == 0.2 and w["60s"]["trades"] == 2
    assert w["5s"]["buy_btc"] == 0.0 and w["5s"]["coverage"] == "COMPLETE"   # a real quiet 5 s
    f.end_coverage()                                                         # disconnect / sequence gap
    assert all(v["coverage"] == "UNAVAILABLE" for v in f.windows(t0 + 21).values())
    f.start_coverage(t0 + 30)                                                # reconnect: windows refill
    w = f.windows(t0 + 40)
    assert w["5s"]["coverage"] == "COMPLETE" and w["15s"]["coverage"] == "PARTIAL"


def test_window_edges_are_exclusive_of_the_start_and_inclusive_of_now():
    from src.signals_display import orderbook_live as obl
    f = obl.TradeFlow(); f.start_coverage(0.0)
    for i, t in enumerate((100.0, 105.0, 109.5, 110.0)):
        f.add(t, "buy", 1.0, 60000.0, str(i))
    w = f.windows(110.0)
    assert w["1s"]["buy_btc"] == 2.0          # (109, 110]: 109.5 and 110
    assert w["5s"]["buy_btc"] == 2.0          # (105, 110]: 105 itself is excluded
    assert w["15s"]["buy_btc"] == 4.0


def test_raw_trades_and_coverage_intervals_are_persisted_with_original_timestamps(tmp_path, monkeypatch):
    import sqlite3
    from scripts import orderbook_service as svc
    monkeypatch.setattr(svc, "DB", tmp_path / "r.sqlite3")
    db = svc.research_db()
    st = svc.State()
    flow = st.flows["coinbase"]
    flow.start_coverage(1795900000.0)
    flow.start_coverage(1795900001.0)                         # already covered: no second START
    raw_time = "2026-11-28T22:00:00.123456Z"
    recv = svc.ts(raw_time) + 0.05                           # received 50 ms after the exchange event
    assert svc.record_trade(flow, raw_time, "buy", "0.5", "60000.1", 42, recv, st.trade_log["coinbase"])
    assert not svc.record_trade(flow, raw_time, "buy", "0.5", "60000.1", 42, recv, st.trade_log["coinbase"])
    assert not svc.record_trade(flow, "2026-11-28T23:00:00Z", "sell", "1", "1", 43, recv,
                                st.trade_log["coinbase"])         # future-dated: rejected, not logged
    flow.end_coverage(1795900200.0)
    svc.flush_trades(db, st); db.commit()
    rows = db.execute("SELECT venue, trade_id, event_at_raw, event_ts, received_ts, side, size, price FROM trades").fetchall()
    assert rows == [("coinbase", "42", raw_time, svc.ts(raw_time), recv, "buy", 0.5, 60000.1)]
    assert db.execute("SELECT venue, event, at FROM trade_coverage ORDER BY at").fetchall() == [
        ("coinbase", "START", 1795900000.0), ("coinbase", "END", 1795900200.0)]
    assert st.trade_log["coinbase"] == [] and flow.coverage_events == []          # drained once
    svc.flush_trades(db, st); db.commit()
    assert db.execute("SELECT COUNT(*) FROM trades").fetchone()[0] == 1
