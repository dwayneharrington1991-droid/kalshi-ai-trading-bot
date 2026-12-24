"""Tests for bounded read-only queries against a synthetic SQLite fixture. A slow query proves the deadline fires mid-query."""
import hashlib
import sqlite3
import time
import pytest
import research_road90_safe_query as Q


@pytest.fixture
def db(tmp_path):
    p = tmp_path / "fixture.sqlite3"
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE t (id INTEGER, v REAL)")
    con.executemany("INSERT INTO t VALUES (?, ?)", [(i, i * 0.5) for i in range(1000)])
    con.commit()
    con.close()
    return p


def test_normal_query_returns_rows(db):
    out = Q.run_bounded(db, "SELECT id, v FROM t WHERE id < 5 ORDER BY id")
    assert out["row_count"] == 5 and out["truncated"] is False


def test_row_cap_truncates_and_flags(db):
    out = Q.run_bounded(db, "SELECT id FROM t", max_rows=10)
    assert out["row_count"] == 10 and out["truncated"] is True


def test_slow_query_is_interrupted_mid_query_by_the_deadline(db):
    slow = ("WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c WHERE x < 300000000) "
            "SELECT COUNT(*) FROM c")
    t0 = time.monotonic()
    with pytest.raises(Q.DeadlineExceeded):
        Q.run_bounded(db, slow, deadline_s=0.5)
    assert time.monotonic() - t0 < 10  # interrupted, not run to completion


@pytest.mark.parametrize("sql", [
    "DELETE FROM t",
    "UPDATE t SET v = 0",
    "SELECT 1; DROP TABLE t",
    "INSERT INTO t VALUES (1, 1.0)",
    "PRAGMA writable_schema = 1",
    "SELECT * FROM t; SELECT 2",
])
def test_writes_and_multi_statements_are_refused(db, sql):
    with pytest.raises(Q.QueryRefused):
        Q.run_bounded(db, sql)


def test_source_database_is_unchanged_after_queries(db):
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    Q.run_bounded(db, "SELECT COUNT(*) FROM t")
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before
