"""Order-book collector persistence: a locked research database must never stop or wedge collection."""
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
obs = pytest.importorskip("orderbook_service")


def row(ts):
    return (ts, "coinbase", "LIVE", 60000.0, 0.01, 1.0, 1.0, 0.1, 0.1, 0.5, 0.2, 3.0, 1.0, 59990.0, 1.0, 60010.0, 0.1,
            1.0, 0.0, 0.0)


def pending():
    return {"rows": [], "trades": [], "coverage": [], "dropped": {}, "last_error": None}


def test_research_db_uses_wal(tmp_path):
    db = obs.research_db(tmp_path / "r.sqlite3")
    assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_locked_database_defers_rows_without_raising_or_holding_a_transaction(tmp_path, monkeypatch):
    path = tmp_path / "r.sqlite3"
    db = obs.research_db(path)
    db.close()
    monkeypatch.setattr(obs, "DB_TIMEOUT_S", 0.2)
    db = sqlite3.connect(path, timeout=0.2)
    blocker = sqlite3.connect(path, timeout=0.2)
    blocker.execute("BEGIN IMMEDIATE")            # another writer holds the write lock
    p = pending()
    p["rows"].append(row(1.0))
    p["trades"].append(("coinbase", "t1", "raw", 1.0, 1.1, "buy", 0.5, 60000.0))
    assert obs.persist(db, p) is False and p["last_error"] and len(p["rows"]) == 1
    assert not db.in_transaction                   # rolled back: no lock left behind
    blocker.rollback()
    p["rows"].append(row(2.0))
    assert obs.persist(db, p) is True and p["rows"] == [] and p["trades"] == []
    assert db.execute("SELECT COUNT(*) FROM book_seconds").fetchone()[0] == 2
    assert db.execute("SELECT COUNT(*) FROM trades").fetchone()[0] == 1


def test_long_reader_does_not_block_the_writer(tmp_path):
    path = tmp_path / "r.sqlite3"
    db = obs.research_db(path)
    p = pending()
    p["rows"].extend(row(float(t)) for t in range(100))
    assert obs.persist(db, p)
    reader = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    cur = reader.execute("SELECT ts FROM book_seconds ORDER BY ts")
    cur.fetchone()                                 # a research read is in progress (open read transaction)
    p["rows"].append(row(100.0))
    assert obs.persist(db, p) is True              # WAL: the writer commits while the read is open


def test_pending_buffers_are_bounded(monkeypatch):
    monkeypatch.setattr(obs, "PENDING_MAX", 5)

    class St:
        trade_log = {"coinbase": [], "kraken": []}

        class F:
            coverage_events = []
        flows = {"coinbase": F(), "kraken": F()}
    p = pending()
    p["rows"].extend(row(float(t)) for t in range(8))
    obs.take_trades(St(), p)
    assert len(p["rows"]) == 5 and p["rows"][0][0] == 3.0 and p["dropped"]["rows"] == 3


def test_level_snapshots_are_compact_bounded_and_isolated(tmp_path):
    import orderbook_service as svc
    view = {"status": "LIVE", "mid": 100000.0,
            "bids": [[100000.0 - 0.5 - i, 0.1 * (i + 1), 0] for i in range(20)],
            "asks": [[100000.0 + 0.5 + i, 0.2 * (i + 1), 0] for i in range(20)]}
    r = svc.levels_row(1.0, "coinbase", view)
    assert r[3] == 10 and len(r[4]) == 160
    lv = svc.unpack_levels(10, r[4])
    assert abs(lv[0][0] - 0.05) < 1e-4 and abs(lv[9][3] - 2.0) < 1e-5
    assert svc.levels_row(1.0, "coinbase", dict(view, status="STALE")) is None
    db = svc.levels_db(tmp_path / "lv.sqlite3")
    rows = [r] * 500
    assert svc.persist_levels(db, rows, 2.0, {}) and rows == []
    assert db.execute("SELECT COUNT(*) FROM book_levels").fetchone()[0] == svc.LEVELS_MAX_PENDING
    db.close()
    bad = svc.levels_db(tmp_path / "lv2.sqlite3")
    bad.execute("DROP TABLE book_levels")
    rows = [r] * 3
    assert svc.persist_levels(bad, rows, 3.0, {}) is False and len(rows) == 3   # failure is contained


def test_loop_watchdog_exits_only_when_the_writer_heartbeat_stalls():
    # 2026-12-01 23:20Z: the collector stayed active 3 h 16 min writing nothing; the watchdog must restart it
    exits = []
    beat = [1000.0]
    obs.loop_watchdog(beat=beat, limit=120.0, clock=lambda: 1100.0, sleep=lambda s: None, exit_=exits.append, once=True)
    assert exits == []
    obs.loop_watchdog(beat=beat, limit=120.0, clock=lambda: 1121.0, sleep=lambda s: None, exit_=exits.append, once=True)
    assert exits == [4]
