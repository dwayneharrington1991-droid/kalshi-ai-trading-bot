"""Sledgehammer 1 batch 1 (shadow only): live market intelligence, flip monitor, new message formats not routable."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_scalp_account as t  # noqa: E402
from test_scalp_account import OPEN, ss, sn  # noqa: E402


def snapshot(tmp_path, now, status="LIVE"):
    venue = {"status": status, "age_s": 0.3, "mid": 60000.0, "best_bid": 59999.9, "best_ask": 60000.1, "cvd_btc": 1.5,
             "walls": [{"side": "bid", "size_btc": 2.5, "price": 59990.0}, {"side": "bid", "size_btc": 0.8, "price": 59995.0},
                       {"side": "ask", "size_btc": 1.2, "price": 60010.0}],
             "trades": {"60s": {"buy_btc": 3.0, "sell_btc": 1.0, "covered_s": 60},
                        "300s": {"buy_btc": 10.0, "sell_btc": 10.0, "covered_s": 300}}}
    p = tmp_path / "orderbook_latest.json"
    p.write_text(json.dumps({"generated_at": now - 0.5, "venues": {"coinbase": venue, "kraken": dict(venue)}}))
    return p


def test_market_intel_separates_walls_from_executed_flow(tmp_path):
    p = snapshot(tmp_path, 1000.0)
    mi = ss.market_intel(1000.0, p)
    cb = mi["venues"]["coinbase"]
    assert mi["status"] == "LIVE" and cb["bid_wall"] == {"size_btc": 2.5, "price": 59990.0}
    assert cb["executed"]["60s"]["one_sided"] == 0.5 and cb["executed"]["300s"]["one_sided"] == 0.0
    assert ss.market_intel(1010.0, p)["status"] == "STALE"                    # snapshot 10.5 s old
    assert ss.market_intel(1000.0, tmp_path / "missing.json")["status"] == "UNAVAILABLE"


def test_flip_monitor_only_in_final_two_minutes_and_uses_executable_ask(tmp_path):
    e = t.engine_at(tmp_path, 700, ub=0.90)
    assert ss.flip_monitor(e, OPEN + 700)["active"] is False
    e = t.engine_at(tmp_path / "b", 790, ub=0.90) if (tmp_path / "b").mkdir() is None else None
    f = ss.flip_monitor(e, OPEN + 790.5)
    assert f["active"] and f["trailing"] == "DOWN" and f["leader"] == "UP"
    assert f["trailing_ask"] == round(1 - 0.90, 4) and f["kalshi_implied_flip"] == round((0.08 + 0.10) / 2, 4)
    assert "not an AI forecast" in f["label"]
    assert ss.flip_monitor(e, OPEN + 820)["status"] == "DATA STALE"            # last quote 30 s old


def test_new_formats_exist_but_cannot_be_delivered():
    for kind in ("BUY_SIGNAL", "SELL_SIGNAL", "FLIP_WARNING", "FLIP_CANCELLED"):
        assert kind not in sn.KIND_PRIORITY and kind not in sn.DEFAULT_CONFIG["kinds"]
    for kind in (sn.TESTING_BUY, sn.TESTING_SELL):                 # owner-approved TESTING kinds: opt-in only
        assert kind in sn.KIND_PRIORITY and kind not in sn.DEFAULT_CONFIG["kinds"]
    previews = sn.synthetic_previews(1796180000.0)
    assert len(previews) == 3 and all(p.startswith("[SYNTHETIC PREVIEW — NOT A SIGNAL]") for p in previews)
    assert all(len(p.splitlines()) == 4 for p in previews)          # tag line + exactly three lines
    assert "BUY SIGNAL · TESTING" in previews[0] and "FINAL 5 MIN" in previews[2]


def test_reporting_reads_never_block_the_quote_loop(tmp_path):
    import inspect
    led = ss.Ledger(tmp_path / "s.sqlite3")
    assert led.db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    for k in range(200):
        led.add(1000.0 + k, "PAPER_SIGNAL", "S1_DV_EDGE", "KXBTC15M-TEST", "UP", 1, .4, t=float(k))
    ro = ss.ReadOnlyLedger(led.path)
    cur = ro.db.execute("SELECT * FROM events")               # a long reporting read is open...
    cur.fetchone()
    led.add(2000.0, "PAPER_SIGNAL", "S1_DV_EDGE", "KXBTC15M-TEST", "UP", 1, .4, t=1.0)   # ...the writer still commits
    assert ss.performance(ro) is not None
    main_src = inspect.getsource(ss.main)
    assert "performance(" not in main_src and "horizon_scoreboard(" not in main_src   # moved to slow_worker
    from scalp_horizons import HorizonJournal
    hj = HorizonJournal(tmp_path / "h.sqlite3")
    assert hj.db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
