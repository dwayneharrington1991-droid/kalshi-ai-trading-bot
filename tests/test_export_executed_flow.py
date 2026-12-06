import csv
import gzip
import hashlib
import io
import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import export_executed_flow as ef  # noqa: E402


def make_db(path, rows_ts, coverage, trades, venue="coinbase"):
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE book_seconds(ts REAL, venue TEXT, status TEXT, trade_cov_s REAL)")
    db.execute("CREATE INDEX book_seconds_ts ON book_seconds(ts)")
    db.execute("CREATE TABLE trades(venue TEXT, trade_id TEXT, event_at_raw TEXT, event_ts REAL, received_ts REAL, "
               "side TEXT, size REAL, price REAL, PRIMARY KEY(venue, trade_id))")
    db.execute("CREATE INDEX trades_received ON trades(received_ts)")
    db.execute("CREATE TABLE trade_coverage(venue TEXT, event TEXT, at REAL)")
    db.executemany("INSERT INTO book_seconds VALUES (?,?,?,?)", [(t, venue, "LIVE", 1.0) for t in rows_ts])
    db.executemany("INSERT INTO trade_coverage VALUES (?,?,?)", [(venue, e, at) for e, at in coverage])
    db.executemany("INSERT INTO trades VALUES (?,?,?,?,?,?,?,?)",
                   [(venue, str(i), "x", rts - 0.1, rts, side, size, 100.0) for i, (rts, side, size) in enumerate(trades)])
    db.commit()
    db.close()


def read(out):
    with gzip.open(out / "executed_flow.csv.gz", "rt") as f:
        return list(csv.DictReader(f))


def test_rebuilds_flow_inside_positive_coverage_only(tmp_path):
    # snapshot loop skipped 110 (overrun - still covered by the lookahead) and hung 112-117 (not covered)
    rows_ts = [t + 0.01 for t in range(101, 121) if t != 110 and not 112 <= t <= 117]
    trades = [(105.2, "buy", 0.5), (105.7, "sell", 0.2), (109.4, "buy", 2.0), (112.5, "buy", 9.0), (118.2, "sell", 1.0)]
    make_db(tmp_path / "db.sqlite3", rows_ts, [("START", 100.0)], trades)
    manifest, digest = ef.export(tmp_path / "db.sqlite3", tmp_path / "out", 100, 120, {"phase": None}, now=200)
    got = read(tmp_path / "out")
    cb = {int(r["ts"]): r for r in got if r["venue"] == "coinbase"}
    assert 109 in cb and float(cb[109]["large_buy_btc"]) == 2.0              # overrun-skipped second still evidenced
    assert not {111, 112, 113, 114} & set(cb)                                  # hung writer: absent, not zero
    assert float(cb[105]["buy_btc"]) == 0.5 and float(cb[105]["sell_btc"]) == 0.2 and cb[105]["n_buy"] == "1"
    assert float(cb[106]["buy_btc"]) == 0.0 and cb[106]["vwap"] == ""          # genuine covered zero-volume second
    assert float(cb[109]["cvd_btc"]) == pytest.approx(2.3)
    assert 115 in cb and cb[115]["segment"] == "1" and float(cb[118]["cvd_btc"]) == -1.0      # CVD restarts after the gap
    v = manifest["venues"]["coinbase"]
    assert v["trades_in_uncovered_seconds"] == 1 and v["trades_in_covered_seconds"] == 4
    assert v["segments"] == 2 and v["missing_runs_utc"][0][0].endswith(":01:51Z")
    k = manifest["venues"]["kraken"]
    assert k["covered_seconds"] == 0 and k["longest_missing_run_s"] == 20     # no capture evidence -> nothing emitted
    raw = (tmp_path / "out" / "manifest.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == digest
    data = (tmp_path / "out" / "executed_flow.csv.gz").read_bytes()
    assert manifest["files"]["executed_flow.csv.gz"]["sha256"] == hashlib.sha256(data).hexdigest()


def test_new_start_without_end_closes_previous_interval_and_end_stops_coverage(tmp_path):
    rows_ts = [t + 0.01 for t in range(101, 125)]
    make_db(tmp_path / "db.sqlite3", rows_ts, [("START", 100.5), ("END", 106.0), ("START", 110.0)], [])
    db = sqlite3.connect(tmp_path / "db.sqlite3")
    assert ef.coverage_intervals(db, "coinbase", 100, 120) == [(100.5, 106.0), (110.0, 120)]
    db.execute("INSERT INTO trade_coverage VALUES ('coinbase','START',115.0)")     # process restart, no END logged
    assert ef.coverage_intervals(db, "coinbase", 100, 120) == [(100.5, 106.0), (110.0, 115.0), (115.0, 120)]
    rows, venues = ef.build(db, 100, 120)
    secs = [r[0] for r in rows if r[1] == "coinbase"]
    assert 100 not in secs and 101 in secs and 104 in secs and 105 not in secs and 106 not in secs and 110 in secs


def test_prior_state_carries_into_window(tmp_path):
    make_db(tmp_path / "db.sqlite3", [t + 0.01 for t in range(101, 115)], [("START", 50.0)], [])
    db = sqlite3.connect(tmp_path / "db.sqlite3")
    assert ef.coverage_intervals(db, "coinbase", 100, 110) == [(100, 110)]


def test_registry_phase_must_have_ended_and_be_pinned(tmp_path):
    plan = {"schema": "sledgehammer-cohort.v1", "registered_at": "2026-12-06T00:00:00Z",
            "protected_windows": {"sealed": ["2026-12-06T00:00:00Z", "2026-12-07T00:00:00Z"]},
            "windows": {"fit": ["2026-12-08T00:00:00Z", "2026-12-09T04:00:00Z"],
                        "calibration": ["2026-12-09T04:00:00Z", "2026-12-10T04:00:00Z"],
                        "prospective": ["2026-12-10T10:00:00Z", "2026-12-11T14:00:00Z"]}}
    p = tmp_path / "plan.json"
    p.write_text(json.dumps(plan))
    sha = hashlib.sha256(p.read_bytes()).hexdigest()

    class A:
        registry, registry_sha256, phase, since, until = str(p), sha, "fit", None, None
    with pytest.raises(SystemExit):
        ef.window_from_args(A, ef.epoch("2026-12-09T03:59:59Z"))
    start, end, meta = ef.window_from_args(A, ef.epoch("2026-12-09T04:00:00Z"))
    assert end - start == 28 * 3600 and meta["phase"] == "fit"
    A.registry_sha256 = "0" * 64
    with pytest.raises(SystemExit):
        ef.window_from_args(A, ef.epoch("2026-12-10T00:00:00Z"))


def test_output_dir_must_be_new(tmp_path):
    make_db(tmp_path / "db.sqlite3", [], [], [])
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "x").write_text("x")
    with pytest.raises(SystemExit):
        ef.export(tmp_path / "db.sqlite3", tmp_path / "out", 100, 120, {}, now=200)



def test_nonlive_and_new_connection_cannot_certify_old_seconds(tmp_path):
    path = tmp_path / "db.sqlite3"
    make_db(path, [104.5, 106.5, 107.5, 108.5], [("START", 100.), ("START", 105.)], [])
    with sqlite3.connect(path) as db:
        db.execute("UPDATE book_seconds SET status='STALE' WHERE ts=104.5")
        rows, _ = ef.build(db, 100, 110)
    assert [r[0] for r in rows] == [105, 106, 107]


def test_bad_trade_timestamp_does_not_turn_into_genuine_zero(tmp_path):
    path = tmp_path / "db.sqlite3"
    make_db(path, [101.5, 102.5, 103.5], [("START", 100.)], [(101.2, "sell", .3)])
    with sqlite3.connect(path) as db:
        db.execute("UPDATE trades SET event_ts=101.3")
        rows, venues = ef.build(db, 100, 104)
    assert [r[0] for r in rows] == [100, 102]
    assert venues["coinbase"]["seconds_invalidated_by_trade"] == 1
    assert [r[2] for r in rows] == [0, 1]
