"""Future-study BIDSHADOW recorder with durable pending decisions.

This module is not imported by the production service. It uses a separate SQLite
ledger and never opens BIDSHADOW-1's frozen JSONL output.
"""
from contextlib import contextmanager
import sqlite3
import threading
from pathlib import Path

from scripts import scalp_bidshadow as v1


VERSION = 2
OUT_PATH = Path.home() / "dual-ai-alerts" / "scalp" / "bid_shadow_v2.sqlite3"


class DurableBidShadow:
    def __init__(self, artifact=v1.ARTIFACT_PATH, out=OUT_PATH, sha=v1.ARTIFACT_SHA):
        self.table = v1.load(artifact, sha)
        self.out = Path(out)
        if self.out.resolve() == v1.OUT_PATH.resolve():
            raise ValueError("BIDSHADOW v2 must not use the frozen BIDSHADOW-1 output")
        if self.out.is_symlink():
            raise ValueError("BIDSHADOW v2 ledger must not be a symlink")
        self.sha = sha
        self.lock = threading.RLock()
        self.pending = []
        self.last_slot = None
        if self.table is not None:
            self._initialize()
            self._restore()

    @contextmanager
    def _connect(self):
        with self.lock:
            db = sqlite3.connect(self.out, timeout=30)
            db.row_factory = sqlite3.Row
            try:
                db.execute("PRAGMA synchronous=FULL")
                yield db
                db.commit()
            except Exception:
                db.rollback()
                raise
            finally:
                db.close()

    def _initialize(self):
        with self._connect() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, VERSION):
                raise ValueError(f"Unsupported BIDSHADOW ledger version: {version}")
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS bidshadow_meta(
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS bidshadow_decisions(
                    id INTEGER PRIMARY KEY,
                    ticker TEXT NOT NULL,
                    side TEXT NOT NULL CHECK(side IN ('UP','DOWN')),
                    d REAL NOT NULL,
                    prediction_ts REAL NOT NULL,
                    bid REAL NOT NULL,
                    ask REAL NOT NULL,
                    q10 REAL NOT NULL,
                    q50 REAL NOT NULL,
                    q90 REAL NOT NULL,
                    artifact_sha256 TEXT NOT NULL,
                    entry REAL,
                    entry_t REAL,
                    deadline REAL NOT NULL,
                    status TEXT NOT NULL CHECK(status IN (
                        'PENDING','OBSERVED','MISSED_ENTRY','UNOBSERVED'
                    )),
                    future_bid REAL,
                    UNIQUE(ticker,side,d)
                );
                CREATE TABLE IF NOT EXISTS bidshadow_slots(
                    id INTEGER PRIMARY KEY,
                    ticker TEXT NOT NULL,
                    slot INTEGER NOT NULL,
                    ts REAL NOT NULL,
                    UNIQUE(ticker,slot)
                );
                """
            )
            db.execute(f"PRAGMA user_version={VERSION}")
            saved = db.execute(
                "SELECT value FROM bidshadow_meta WHERE key='artifact_sha256'"
            ).fetchone()
            if saved is not None and saved["value"] != self.sha:
                raise ValueError("BIDSHADOW v2 ledger is pinned to a different artifact")
            db.execute(
                "INSERT OR IGNORE INTO bidshadow_meta(key,value) VALUES('artifact_sha256',?)",
                (self.sha,),
            )

    def _restore(self):
        with self._connect() as db:
            last = db.execute(
                "SELECT ticker,slot FROM bidshadow_slots ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if last is not None:
                self.last_slot = (last["ticker"], last["slot"])
            rows = db.execute(
                "SELECT * FROM bidshadow_decisions WHERE status='PENDING' ORDER BY id"
            ).fetchall()
            self.pending = [dict(row) for row in rows]

    def _save_entry(self, decision, ask, quote_t):
        deadline = quote_t + v1.HORIZON_S + v1.DELAY_S + v1.FILL_WINDOW_S
        with self._connect() as db:
            cursor = db.execute(
                """UPDATE bidshadow_decisions SET entry=?,entry_t=?,deadline=?
                   WHERE id=? AND status='PENDING' AND entry IS NULL""",
                (ask, quote_t, deadline, decision["id"]),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("BIDSHADOW v2 entry state changed unexpectedly")
        decision.update(entry=ask, entry_t=quote_t, deadline=deadline)

    def _close(self, decision, status, bid=None):
        with self._connect() as db:
            cursor = db.execute(
                """UPDATE bidshadow_decisions SET status=?,future_bid=?
                   WHERE id=? AND status='PENDING'""",
                (status, bid, decision["id"]),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("BIDSHADOW v2 outcome state changed unexpectedly")
        self.pending.remove(decision)

    def _record_predictions(self, market, ts, quote_t, slot, candidates):
        deadline = quote_t + v1.DELAY_S + v1.FILL_WINDOW_S
        ids = []
        with self._connect() as db:
            slot_cursor = db.execute(
                "INSERT OR IGNORE INTO bidshadow_slots(ticker,slot,ts) VALUES(?,?,?)",
                (market["ticker"], slot[1], round(ts, 3)),
            )
            if slot_cursor.rowcount != 1:
                self.last_slot = slot
                return
            for record in candidates:
                cursor = db.execute(
                    """INSERT OR IGNORE INTO bidshadow_decisions
                       (ticker,side,d,prediction_ts,bid,ask,q10,q50,q90,artifact_sha256,
                        deadline,status)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,'PENDING')""",
                    (
                        market["ticker"],
                        record["side"],
                        record["d"],
                        record["ts"],
                        record["bid"],
                        record["ask"],
                        record["q10"],
                        record["q50"],
                        record["q90"],
                        self.sha,
                        deadline,
                    ),
                )
                if cursor.rowcount == 1:
                    ids.append(cursor.lastrowid)
            if ids:
                placeholders = ",".join("?" for _ in ids)
                rows = db.execute(
                    f"SELECT * FROM bidshadow_decisions WHERE id IN ({placeholders}) ORDER BY id",
                    ids,
                ).fetchall()
            else:
                rows = []
        self.pending.extend(dict(row) for row in rows)
        self.last_slot = slot

    def step(self, ts, market, row, fresh):
        if self.table is None or market is None:
            return
        t = ts - market["opens"]
        quote_t = v1._num((row or {}).get("quote_t"), -1e9) if row is not None else None
        for decision in list(self.pending):
            if decision["ticker"] != market["ticker"] or t > decision["deadline"]:
                self._close(
                    decision,
                    "MISSED_ENTRY" if decision["entry"] is None else "UNOBSERVED",
                )
                continue
            if row is None or quote_t is None:
                continue
            if decision["entry"] is None:
                entry_start = decision["d"] + v1.DELAY_S
                entry_end = entry_start + v1.FILL_WINDOW_S
                if entry_start <= quote_t <= entry_end:
                    ask = v1._quote(row, decision["side"], True)
                    if ask is not None and ask <= decision["ask"] + 1e-9:
                        self._save_entry(decision, ask, quote_t)
                elif quote_t > entry_end:
                    self._close(decision, "MISSED_ENTRY")
            else:
                exit_start = decision["entry_t"] + v1.HORIZON_S + v1.DELAY_S
                exit_end = exit_start + v1.FILL_WINDOW_S
                if exit_start <= quote_t <= exit_end:
                    bid = v1._quote(row, decision["side"], False)
                    if bid is not None:
                        self._close(decision, "OBSERVED", bid)
                elif quote_t > exit_end:
                    self._close(decision, "UNOBSERVED")

        slot = (market["ticker"], int(t // v1.STEP_S))
        if slot == self.last_slot or not fresh or row is None or quote_t is None:
            return
        if t + v1.DELAY_S + v1.FILL_WINDOW_S + v1.HORIZON_S + v1.DELAY_S + v1.FILL_WINDOW_S >= v1.CLOSE_S:
            self._record_predictions(market, ts, quote_t, slot, [])
            return
        candidates = []
        for side in v1.SIDES:
            bid, ask = v1._quote(row, side, False), v1._quote(row, side, True)
            if bid is None or ask is None:
                continue
            quantiles = v1.predict(self.table, bid, ask)
            candidates.append(
                {
                    "side": side,
                    "d": round(quote_t, 3),
                    "ts": round(ts, 3),
                    "bid": bid,
                    "ask": ask,
                    "q10": round(quantiles["0.1"], 4),
                    "q50": round(quantiles["0.5"], 4),
                    "q90": round(quantiles["0.9"], 4),
                }
            )
        self._record_predictions(market, ts, quote_t, slot, candidates)

    def summary(self):
        if self.table is None:
            return {
                "status": "MODEL UNAVAILABLE",
                "artifact_sha256": None,
                "label": "BIDSHADOW-2 durable future-study recorder; not a BUY strategy",
            }
        with self._connect() as db:
            counts = dict(
                db.execute(
                    "SELECT status,COUNT(*) FROM bidshadow_decisions GROUP BY status"
                ).fetchall()
            )
            total = db.execute("SELECT COUNT(*) FROM bidshadow_decisions").fetchone()[0]
        return {
            "status": "SHADOW INFERENCE",
            "predictions": total,
            "pending": counts.get("PENDING", 0),
            "observed": counts.get("OBSERVED", 0),
            "missed_entry": counts.get("MISSED_ENTRY", 0),
            "unobserved": counts.get("UNOBSERVED", 0),
            "artifact_sha256": self.sha,
            "recorder_version": VERSION,
            "label": "BIDSHADOW-2 durable future-study recorder; not a BUY strategy",
        }
