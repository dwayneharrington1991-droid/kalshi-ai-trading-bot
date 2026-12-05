"""Continuous shadow opportunity scanner (frozen XEX-TOX): pinned model, multiple independent opportunities per
market, cooldown/caps, horizon exits after fees, scanning resumes after exits, stale data blocks signals."""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import scalp_opportunity as so  # noqa: E402
import smart_scalp_service as ss  # noqa: E402

MODEL = ROOT / "research_artifacts" / "hznp" / "xex_tox_model.json"
OPEN = 1_800_000_000.0
MKT = {"ticker": "KXBTC15M-TEST", "opens": OPEN, "closes": OPEN + 900}


def intel(one_sided, status="LIVE"):
    win = lambda v, w: {"one_sided": v, "covered_s": w}
    venue = {"status": status, "executed": {"60s": win(one_sided, 60), "300s": win(one_sided, 300)}}
    return {"status": "LIVE" if status == "LIVE" else "STALE", "venues": {"coinbase": venue, "kraken": dict(venue)}}


def row(ub, size=50):
    return {"ub": ub, "ua": round(ub + .02, 2), "ubs": size, "uas": size, "db": round(.98 - ub, 2),
            "da": round(1 - ub, 2), "dbs": size, "das": size}


def scanner(tmp_path):
    return so.ToxScanner(ss.Ledger(tmp_path / "l.sqlite3"), so.load_model(MODEL))


def kinds(sc_, kind):
    return sc_.ledger.db.execute("SELECT side, price, net FROM events WHERE kind=? ORDER BY id", (kind,)).fetchall()


def test_model_is_pinned_and_tampering_is_refused(tmp_path):
    assert so.load_model(MODEL)["features"] == ["cb_vpin300", "kr_vpin300", "cb_vpin60", "kr_vpin60"]
    bad = tmp_path / "m.json"
    shutil.copy(MODEL, bad)
    bad.write_text(bad.read_text().replace('"horizon_s": 300', '"horizon_s": 301'))
    assert so.load_model(bad) is None


def test_scans_whole_market_takes_multiple_opportunities_and_resumes_after_exits(tmp_path):
    s = scanner(tmp_path)
    s.new_market(MKT["ticker"])
    for k in range(0, 560, 2):                                  # strong Kraken/Coinbase buying the whole time
        s.step(OPEN + k, MKT, row(.40), True, intel(.9))
    sig = kinds(s, "SHADOW_TOX_SIGNAL")
    assert sig and all(side == "UP" for side, _, _ in sig)       # DOWN never qualifies on buy-side pressure
    ts = [r[0] for r in s.ledger.db.execute("SELECT ts FROM events WHERE kind='SHADOW_TOX_SIGNAL' ORDER BY ts")]
    assert all(b - a >= so.COOLDOWN_S for a, b in zip(ts, ts[1:]))   # cooldown, never duplicated
    exits = kinds(s, "SHADOW_TOX_EXIT")
    assert exits and all(net == round(ss.sc.exit_net(.40, .42, 1.0), 4) for _, _, net in exits)   # both fees
    # entries kept being taken after earlier shadow positions closed (not one-and-done), with <= 3 open at once
    first_exit = s.ledger.db.execute("SELECT MIN(ts) FROM events WHERE kind='SHADOW_TOX_EXIT'").fetchone()[0]
    assert any(t > first_exit for t in ts) and len(s.open) <= so.MAX_OPEN
    assert max(ts) <= MKT["closes"] - so.HORIZON_S - so.DELAY_S - 10   # no entry too late for the horizon


def test_stale_data_blocks_signals_and_restart_reopens_pending_entries(tmp_path):
    s = scanner(tmp_path)
    s.new_market(MKT["ticker"])
    s.step(OPEN + 100, MKT, row(.40), False, intel(.9))
    s.step(OPEN + 102, MKT, row(.40), True, intel(.9, status="RESYNC"))
    assert kinds(s, "SHADOW_TOX_SIGNAL") == [] and s.view_cache["status"] == "DATA STALE"
    s.step(OPEN + 104, MKT, row(.40), True, intel(.9))
    assert len(kinds(s, "SHADOW_TOX_SIGNAL")) == 1
    s2 = so.ToxScanner(s.ledger, so.load_model(MODEL))
    s2.restore()
    assert len(s2.open) == 1 and s2.open[0]["side"] == "UP"
    summary = s2.summary()
    assert summary["signals"] == 1 and "not validated" in summary["label"]


def test_restart_preserves_per_side_cooldown_for_current_market(tmp_path):
    s = scanner(tmp_path)
    s.new_market(MKT["ticker"])
    s.step(OPEN + 100, MKT, row(.40), True, intel(.9))
    assert len(kinds(s, "SHADOW_TOX_SIGNAL")) == 1

    restarted = scanner(tmp_path)
    restarted.restore()
    queries = []
    restarted.ledger.db.set_trace_callback(queries.append)
    restarted.new_market(MKT["ticker"])
    assert queries == []
    restarted.ledger.db.set_trace_callback(None)
    restarted.step(OPEN + 120, MKT, row(.40), True, intel(.9))
    assert len(kinds(restarted, "SHADOW_TOX_SIGNAL")) == 1

    restarted.step(OPEN + 160, MKT, row(.40), True, intel(.9))
    assert len(kinds(restarted, "SHADOW_TOX_SIGNAL")) == 2


def test_missing_horizon_bid_is_counted_as_conservative_loss_not_excluded(tmp_path):
    s = scanner(tmp_path)
    s.new_market(MKT["ticker"])
    s.step(OPEN + 100, MKT, row(.40), True, intel(.9))
    missing = {**row(.40), "ub": None, "ua": None, "ubs": None, "uas": None,
               "db": None, "da": None, "dbs": None, "das": None}
    s.step(OPEN + 100 + so.DELAY_S + so.HORIZON_S, MKT, missing, True, intel(.9))

    exit_row = s.ledger.db.execute(
        "SELECT price, net, detail FROM events WHERE kind='SHADOW_TOX_EXIT'"
    ).fetchone()
    summary = s.summary()
    expected_loss = round(-.42 - ss.sc.fee(.42, 1, 1.0), 4)
    assert exit_row[0] is None and exit_row[1] == expected_loss
    assert "conservative full-loss score" in exit_row[2]
    assert summary["signals"] == summary["closed"] == summary["scored"] == 1
    assert summary["wins"] == 0 and summary["net_total"] == round(expected_loss, 2)


def test_legacy_unscored_exit_is_conservatively_recovered_without_rewriting_ledger(tmp_path):
    s = scanner(tmp_path)
    entry_id = s.ledger.add(OPEN + 100, s.KIND_SIGNAL, s.BOOK, MKT["ticker"], "UP", 1, .42)
    exit_id = s.ledger.add(OPEN + 405, s.KIND_EXIT, s.BOOK, MKT["ticker"], "UP", 1, None,
                          signal_id=entry_id, reason="no fresh executable bid at the horizon (unscored)")

    summary = s.summary()
    persisted = s.ledger.db.execute("SELECT net FROM events WHERE id=?", (exit_id,)).fetchone()[0]
    assert persisted is None
    assert summary["scored"] == 1 and summary["unscored"] == 0 and summary["wins"] == 0
    assert summary["net_total"] == round(-.42 - ss.sc.fee(.42, 1, 1.0), 2)


def _books(n=600, t0=1000.0):
    import math as _m
    import scalp_chart2 as c2
    b = {("coinbase", k): c2.Series() for k in ("mid", "buy_1s", "sell_1s", "cvd")}
    cvd = 0.0
    for i in range(n):
        t = t0 + i
        mid = 60000 + 30 * _m.sin(i / 37) + 0.05 * i
        buy, sell = 0.5 + 0.4 * _m.sin(i / 11) ** 2, 0.4 + 0.3 * _m.cos(i / 13) ** 2
        cvd += buy - sell
        for k, v in (("mid", mid), ("buy_1s", buy), ("sell_1s", sell), ("cvd", cvd)):
            b[("coinbase", k)].t.append(t)
            b[("coinbase", k)].v.append(v)
    return b


def test_live_chart2_features_equal_the_research_code():
    import pytest
    pytest.importorskip("numpy")
    import research_xex as rx
    import scalp_chart2 as c2
    books = _books()
    for T, sg, opens, mom in ((1550.0, 1, 1100.0, 3.0), (1599.0, -1, 1300.0, -12.0), (1450.0, 1, 1449.0, None)):
        live = c2.chart2(books, T, sg, opens, mom)
        ref = rx.extra_features(T, sg, books, opens=opens, k_mom120=mom)
        assert {k: live[k] for k in c2.FEATURES} == {k: ref[k] for k in c2.FEATURES}


def test_chart_scanner_pinned_floor_and_machinery(tmp_path, monkeypatch):
    assert so.load_model(ROOT / "research_artifacts/hznp/xex_chart2_model.json", so.CHART2_SHA)["features"][0] == "a_vwap_dev"
    model = so.load_model(ROOT / "research_artifacts/hznp/xex_chart2_model.json", so.CHART2_SHA)
    s = so.ChartScanner(ss.Ledger(tmp_path / "l.sqlite3"), model)
    s.new_market(MKT["ticker"])
    books = _books(n=900, t0=OPEN + 100 - 899)                 # newest Coinbase row at the decision time
    ctx = {"books": books, "now": OPEN + 100, "k_mom120": {"UP": 1.0, "DOWN": -1.0}}
    probs = iter([0.69, 0.10, 0.71, 0.10])                    # UP below the floor once, then at/above it
    monkeypatch.setattr(s, "probability", lambda side, ts, market, intel, c: next(probs))
    s.step(OPEN + 100, MKT, row(.40), True, None, ctx)
    s.step(OPEN + 102, MKT, row(.40), True, None, dict(ctx, now=OPEN + 102))
    sig = kinds(s, "SHADOW_CHART2_SIGNAL")
    assert sig == [("UP", .42, None)] and s.view_cache["call_above"] == 0.70
    stale = dict(ctx, now=OPEN + 900)                          # Coinbase rows too old -> no signal
    s.step(OPEN + 200, MKT, row(.40), True, None, stale)
    assert s.view_cache["status"] == "DATA STALE"


def test_coinbase_history_reads_incrementally_and_stays_bounded(tmp_path):
    import sqlite3
    import scalp_chart2 as c2
    db = tmp_path / "ob.sqlite3"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE book_seconds(ts REAL, venue TEXT, status TEXT, mid REAL, buy_1s REAL, sell_1s REAL, cvd REAL)")
    con.executemany("INSERT INTO book_seconds VALUES (?,?,?,?,?,?,?)",
                    [(1000.0 + i, v, "LIVE", 60000.0 + i, 0.1, 0.2, float(i)) for i in range(3000) for v in ("coinbase", "kraken")])
    con.commit()
    h = c2.CoinbaseHistory(db)
    assert h.refresh(4000.0) == 1799                           # rows in (now - 30 min, now], Coinbase only
    con.execute("INSERT INTO book_seconds VALUES (4000.0, 'coinbase', 'LIVE', 1, 0.1, 0.2, 1)")
    con.commit()
    assert h.refresh(4000.5) == 1 and len(h.books[("coinbase", "mid")].t) <= 1801
