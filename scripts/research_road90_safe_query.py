"""Bounded, interruptible, read-only SQLite queries (R90-113). Used for any research read of a database.

Guarantees:
- The database opens read-only (URI mode=ro) with query_only=1.
- Only a single SELECT (or WITH ... SELECT) statement is accepted (no semicolons, no write keywords).
- A real deadline: SQLite's progress handler checks the clock during execution and interrupts the query when the
  deadline passes. (Checking between queries is NOT enough; that was the earlier breach.)
- A row cap: the result is cut off and flagged when it would exceed max_rows.
Raises DeadlineExceeded or QueryRefused; never writes.
"""
from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path

DEFAULT_DEADLINE_S = 10.0
DEFAULT_MAX_ROWS = 10_000
_WRITE_WORDS = re.compile(r"\b(insert|update|delete|drop|alter|create|replace|attach|detach|pragma|vacuum)\b", re.I)


class QueryRefused(ValueError):
    pass


class DeadlineExceeded(RuntimeError):
    pass


def check_statement(sql: str) -> str:
    s = sql.strip()
    if s.endswith(";"):
        s = s[:-1].rstrip()
    if ";" in s:
        raise QueryRefused("only a single statement is allowed")
    if not re.match(r"^(select|with)\b", s, re.I):
        raise QueryRefused("only SELECT (or WITH ... SELECT) statements are allowed")
    if _WRITE_WORDS.search(s):
        raise QueryRefused("write or schema keyword found")
    return s


def run_bounded(db_path: Path, sql: str, params=(), deadline_s: float = DEFAULT_DEADLINE_S,
                max_rows: int = DEFAULT_MAX_ROWS) -> dict:
    stmt = check_statement(sql)
    uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=5)
    try:
        con.execute("PRAGMA query_only = 1")
        t0 = time.monotonic()
        timed_out = {"flag": False}

        def _interrupt():
            if time.monotonic() - t0 > deadline_s:
                timed_out["flag"] = True
                return 1  # non-zero aborts the running statement
            return 0

        con.set_progress_handler(_interrupt, 10_000)
        rows, truncated = [], False
        try:
            cur = con.execute(stmt, params)
            for row in cur:
                if len(rows) >= max_rows:
                    truncated = True
                    break
                rows.append(row)
        except sqlite3.OperationalError as exc:
            if timed_out["flag"] or "interrupted" in str(exc).lower():
                raise DeadlineExceeded(f"query exceeded {deadline_s} s deadline") from None
            raise
        elapsed = time.monotonic() - t0
        if timed_out["flag"]:
            raise DeadlineExceeded(f"query exceeded {deadline_s} s deadline")
        return {"rows": rows, "row_count": len(rows), "truncated": truncated, "elapsed_s": round(elapsed, 3)}
    finally:
        con.close()
