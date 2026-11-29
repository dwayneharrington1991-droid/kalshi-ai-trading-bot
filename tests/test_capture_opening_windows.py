"""Opening-window capture: receipt-time window (open-180 s, open], coverage flags, append-only, no labels."""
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
    for i, rts in enumerate((O - 200, O - 179, O - 1, O, O + 0.5)):
        f.execute("INSERT INTO trades VALUES('coinbase', ?, 'raw', ?, ?, 'buy', 0.1, 60000)", (str(i), rts - .1, rts))
    f.execute("INSERT INTO trades VALUES('kraken', 'k', 'raw', ?, ?, 'buy', 0.1, 60000)", (O - 5, O - 5))
    f.execute("INSERT INTO trade_coverage VALUES('coinbase', 'START', ?)", (start_at,)); f.commit()
    return tmp / "a.db", tmp / "f.db"


def test_window_is_receipt_bounded_and_label_free(tmp_path):
    a, f = _dbs(tmp_path, O - 3600)
    now = datetime.fromtimestamp(O + 60, timezone.utc)
    assert cap.run(a, f, now, tmp_path / "out") == 1
    assert cap.run(a, f, now, tmp_path / "out") == 0                     # append-only, never duplicated
    [row] = [json.loads(x) for x in gzip.open(next((tmp_path / "out").glob("*.gz")), "rt")]
    assert [t["event_id"] for t in row["coinbase_spot"]["ticks"]] == ["1", "2", "3"]
    assert row["missing_flags"] == [] and "label" not in row


def test_coverage_gap_is_flagged(tmp_path):
    a, f = _dbs(tmp_path, O - 60)                                        # channel started inside the window
    cap.run(a, f, datetime.fromtimestamp(O + 60, timezone.utc), tmp_path / "out")
    [row] = [json.loads(x) for x in gzip.open(next((tmp_path / "out").glob("*.gz")), "rt")]
    assert "TRADE_CHANNEL_NOT_CONTINUOUSLY_COVERED" in row["missing_flags"]
