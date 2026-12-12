"""Engine F adapter: derivatives data (funding, open interest, basis) as input receipts (research only).

The collector writes deriv_snapshots (ts, venue, mark, index_px, funding, ...) to a WAL SQLite file. This adapter:
  1. measures coverage as (newest ts - oldest ts) over the store, read-only;
  2. abstains with insufficient_history until at least MIN_DAYS of coverage exist;
  3. even with enough history, abstains with no_registered_model, because no frozen derivatives probability model
     exists. The status doc gates Engine F features on >= 5 days collected and registration, not on a model.
Input receipts name the newest snapshot per venue, so downstream evaluation can check timing.
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_engine_interface as I  # noqa: E402

MIN_DAYS = 5.0
VERSION = "derivatives-collector-coverage-gate/1"
HORIZON_S = 300


def coverage(db_path: Path) -> dict:
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
    try:
        n, lo, hi = db.execute("SELECT COUNT(*), MIN(ts), MAX(ts) FROM deriv_snapshots").fetchone()
        per_venue = dict(db.execute("SELECT venue, MAX(ts) FROM deriv_snapshots GROUP BY venue").fetchall())
    finally:
        db.close()
    days = (hi - lo) / 86400.0 if n else 0.0
    return {"rows": n, "oldest": lo, "newest": hi, "days": days, "newest_by_venue": per_venue}


def emit(db_path: Path, market_ticker: str, side: str, decision_t: float, emitted_at: float) -> I.EngineOutput:
    cov = coverage(db_path)
    receipts = {f"newest_{v}": ts for v, ts in cov["newest_by_venue"].items() if ts <= decision_t}
    if not receipts:
        receipts = {"newest_snapshot": decision_t}
    common = dict(engine_id="F", engine_version=VERSION, model_digest=None, market_ticker=market_ticker, side=side,
                  decision_t=decision_t, emitted_at=emitted_at, input_receipts=receipts, horizon_s=HORIZON_S)
    if cov["days"] < MIN_DAYS:
        return I.make(**common, probability=None, abstain=True, abstain_reason="insufficient_history")
    return I.make(**common, probability=None, abstain=True, abstain_reason="no_registered_model")
