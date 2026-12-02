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
