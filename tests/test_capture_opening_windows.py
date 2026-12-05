"""Opening capture retains the as-of warmup without reading receipts at or after open."""
import gzip
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import capture_opening_windows as cap  # noqa: E402

OPEN = "2026-11-29T07:15:00+00:00"
O = datetime.fromisoformat(OPEN).timestamp()


def _dbs(tmp, start_at):
    a = sqlite3.connect(tmp / "a.db")
    a.execute("CREATE TABLE openings(ticker, opens_at, closes_at, kind)")
    a.execute("INSERT INTO openings VALUES('T', ?, '2026-11-29T07:30:00+00:00', 'READY')", (OPEN,)); a.commit()
    f = sqlite3.connect(tmp / "f.db")
    f.execute("CREATE TABLE trades(venue, trade_id, event_at_raw, event_ts, received_ts, side, size, price)")
    f.execute("CREATE TABLE trade_coverage(venue, event, at)")
    receipts = [O - 200, O - 181, *(O - i for i in range(179, 0, -1)), O, O + .5]
    for i, rts in enumerate(receipts):
        event = datetime.fromtimestamp(rts, timezone.utc).isoformat()
        f.execute("INSERT INTO trades VALUES('coinbase', ?, ?, ?, ?, 'buy', 0.1, 60000)",
                  (str(i), event, rts, rts))
    f.execute("INSERT INTO trades VALUES('kraken', 'k', 'raw', ?, ?, 'buy', 0.1, 60000)", (O - 5, O - 5))
    f.execute("INSERT INTO trade_coverage VALUES('coinbase', 'START', ?)", (start_at,)); f.commit()
    return tmp / "a.db", tmp / "f.db"


def test_window_is_receipt_bounded_and_label_free(tmp_path):
    a, f = _dbs(tmp_path, O - 3600)
    now = datetime.fromtimestamp(O + 60, timezone.utc)
    assert cap.run(a, f, now, tmp_path / "out") == 1
    assert cap.run(a, f, now, tmp_path / "out") == 0                     # append-only, never duplicated
    [row] = [json.loads(x) for x in gzip.open(next((tmp_path / "out").glob("*.gz")), "rt")]
    assert [t["event_id"] for t in row["coinbase_spot"]["ticks"]] == [str(i) for i in range(1, 181)]
    from research_opening_sequence import log_path

    assert len(log_path(row["coinbase_spot"]["ticks"], datetime.fromisoformat(OPEN))) == 180
    assert row["missing_flags"] == [] and "label" not in row


def test_coverage_gap_is_flagged(tmp_path):
    a, f = _dbs(tmp_path, O - 60)                                        # channel started inside the window
    cap.run(a, f, datetime.fromtimestamp(O + 60, timezone.utc), tmp_path / "out")
    [row] = [json.loads(x) for x in gzip.open(next((tmp_path / "out").glob("*.gz")), "rt")]
    assert "TRADE_CHANNEL_NOT_CONTINUOUSLY_COVERED" in row["missing_flags"]


def test_trade_window_query_uses_the_receipt_index_not_the_venue_primary_key(tmp_path):
    # production schema without ANALYZE stats: a plain venue= filter made SQLite walk every coinbase trade
    f = sqlite3.connect(tmp_path / "p.db")
    f.execute("CREATE TABLE trades(venue TEXT, trade_id TEXT, event_at_raw TEXT, event_ts REAL, received_ts REAL, "
              "side TEXT, size REAL, price REAL, PRIMARY KEY(venue, trade_id))")
    f.execute("CREATE INDEX trades_received ON trades(received_ts)")
    f.execute("CREATE TABLE trade_coverage(venue TEXT, event TEXT, at REAL)")
    seen = []
    f.set_trace_callback(seen.append)
    cap.window_row(f, "T", OPEN, "2026-11-29T07:30:00+00:00", datetime.fromtimestamp(O + 60, timezone.utc))
    f.set_trace_callback(None)
    sql = next(s for s in seen if "FROM trades" in s)
    plan = " ".join(r[-1] for r in f.execute("EXPLAIN QUERY PLAN " + sql))
    assert "trades_received" in plan, plan


def test_captured_reads_only_the_day_files_the_lookback_can_touch(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    for day, mid in (("20261101", "OLD"), ("20261128", "Y"), ("20261129", "T")):
        with gzip.open(out / f"{day}.jsonl.gz", "wt") as fh:
            fh.write(json.dumps({"market_id": mid}) + "\n")
    now = datetime.fromtimestamp(O + 60, timezone.utc)
    assert cap.captured(out, now) == {"Y", "T"}
    assert cap.captured(out) == {"OLD", "Y", "T"}


def test_alerts_db_is_released_before_the_slow_trade_queries(tmp_path, monkeypatch):
    a, f = _dbs(tmp_path, O - 3600)
    db = sqlite3.connect(a)                               # several openings: a lazy cursor stays open between rows
    for k in (1, 2):
        db.execute("INSERT INTO openings VALUES(?, ?, ?, 'READY')", (f"T{k}", OPEN, "2026-11-29T07:30:00+00:00"))
    db.commit()
    db.close()
    real = cap.window_row

    def probe(*args):
        w = sqlite3.connect(a, timeout=0)                 # the live alert service must be able to write meanwhile
        w.execute("CREATE TABLE IF NOT EXISTS probe(x)")
        w.execute("INSERT INTO probe VALUES(1)")
        w.commit()
        w.close()
        return real(*args)

    monkeypatch.setattr(cap, "window_row", probe)
    assert cap.run(a, f, datetime.fromtimestamp(O + 60, timezone.utc), tmp_path / "out") == 3
