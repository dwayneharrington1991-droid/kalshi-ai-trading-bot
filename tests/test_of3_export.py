"""OF3: receipt-proven trades, strict cutoffs, unbroken capture intervals, append-only records."""
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import export_of3_records as ex3  # noqa: E402
import research_order_flow_value as rv  # noqa: E402

OPEN = datetime(2026, 11, 29, 4, 0, tzinfo=timezone.utc)
O = OPEN.timestamp()


def _flow(path, end_gap=None, late_trade=True):
    db = sqlite3.connect(path)
    db.execute("""CREATE TABLE book_seconds(ts REAL, venue TEXT, status TEXT, mid REAL, spread REAL, bid_025 REAL,
        ask_025 REAL, imb_010 REAL, imb_025 REAL, buy_1s REAL, sell_1s REAL, cvd REAL, top_bid_wall REAL,
        top_bid_wall_px REAL, top_ask_wall REAL, top_ask_wall_px REAL, event_age REAL, trade_cov_s REAL,
        large_buy_1s REAL, large_sell_1s REAL)""")
    db.execute("CREATE TABLE trades(venue TEXT, trade_id TEXT, event_at_raw TEXT, event_ts REAL, received_ts REAL, "
               "side TEXT, size REAL, price REAL, PRIMARY KEY(venue, trade_id))")
    db.execute("CREATE TABLE trade_coverage(venue TEXT, event TEXT, at REAL)")
    for v in ("coinbase", "kraken"):
        db.execute("INSERT INTO trade_coverage VALUES (?,?,?)", (v, "START", O - 3600))
        if end_gap and v == "kraken":
            db.execute("INSERT INTO trade_coverage VALUES (?,?,?)", (v, "END", O - end_gap))
            db.execute("INSERT INTO trade_coverage VALUES (?,?,?)", (v, "START", O - end_gap + 5))
        for i in range(-400, 30):
            t = O + i
            db.execute("INSERT INTO book_seconds VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (t, v, "LIVE", 60000 + i * 0.1, 0.1, 5, 4, 0.1, 0.2, 0.5, 0.25, 0, 3, 59990, 2, 60010, 0.2,
                        1.0, 0, 0))
        for i in range(-350, 0, 2):                          # one trade every 2 s before the open
            db.execute("INSERT INTO trades VALUES (?,?,?,?,?,?,?,?)",
                       (v, f"{v}{i}", "x", O + i - 0.05, O + i, "buy" if i % 4 else "sell", 0.1, 60000.0))
        if late_trade:                                        # after the open: must never count for the open
            db.execute("INSERT INTO trades VALUES (?,?,?,?,?,?,?,?)", (v, f"{v}late", "x", O + 5, O + 5.1, "buy", 50.0, 60000.0))
    db.commit()


def _alerts(path):
    a = sqlite3.connect(path)
    a.execute("CREATE TABLE openings (ticker, opens_at, generated_at, kind, live, live_up)")
    a.execute("CREATE TABLE outcomes7 (ticker, opens_at, outcome, seen_at)")
    a.execute("CREATE TABLE first6 (ticker, opens_at, locked_at, p_up, direction, version, reference_open)")
    a.execute("CREATE TABLE first6_outcomes (ticker, opens_at, reference_open, reference_6m, outcome, recorded_at)")
    a.execute("CREATE TABLE minute6 (ticker, opens_at, locked_at)")
    o = OPEN.isoformat()
    a.execute("INSERT INTO openings VALUES ('M1',?,?,?,?,?)", (o, (OPEN + timedelta(seconds=3)).isoformat(), "READY", "UP", .6))
    a.execute("INSERT INTO outcomes7 VALUES ('M1',?, 'UP', ?)", (o, (OPEN + timedelta(minutes=16)).isoformat()))
    a.execute("INSERT INTO first6 VALUES ('M1',?,?,0.45,'WAIT','v0',60000)", (o, (OPEN + timedelta(seconds=12)).isoformat()))
    a.execute("INSERT INTO first6_outcomes VALUES ('M1',?,1,2,'DOWN',?)", (o, (OPEN + timedelta(minutes=6, seconds=12)).isoformat()))
    a.execute("INSERT INTO minute6 VALUES ('M1',?,?)", (o, (OPEN + timedelta(minutes=6, seconds=6)).isoformat()))
    a.commit()


def test_records_use_only_evidence_before_the_strict_cutoff_and_are_append_only(tmp_path):
    _flow(tmp_path / "f.db"); _alerts(tmp_path / "a.db")
    counts = ex3.export(tmp_path / "a.db", tmp_path / "f.db", tmp_path / "out", start=OPEN)
    assert counts["first6"]["records"] == 1 and counts["opening_final"]["records"] == 1
    assert counts["minute6_final"]["records"] == 0           # book rows stop at +30 s: honest exclusion
    rec = json.loads((tmp_path / "out" / "first6.jsonl").read_text())
    assert rec["decision_at"] == OPEN.isoformat()             # exact opening second, not the +12 s lock
    tv = rec["families"]["trades"]["values"]
    assert tv["coinbase_buy_300s"] < 50                        # the 50 BTC trade after the open is excluded
    assert all(datetime.fromisoformat(f["received_at"]) <= OPEN for f in rec["families"].values())
    again = ex3.export(tmp_path / "a.db", tmp_path / "f.db", tmp_path / "out", start=OPEN)
    assert again["first6"]["added"] == 0 and again["first6"]["records"] == 1


def test_a_capture_break_inside_the_window_excludes_the_decision(tmp_path):
    _flow(tmp_path / "f.db", end_gap=120); _alerts(tmp_path / "a.db")
    ex3.export(tmp_path / "a.db", tmp_path / "f.db", tmp_path / "out", start=OPEN)
    exc = [json.loads(x) for x in (tmp_path / "out" / "first6.exclusions.jsonl").read_text().splitlines()]
    assert exc and "unbroken trade capture" in exc[0]["reason"]


@pytest.mark.parametrize("target", ["opening_final", "first6", "minute6_final"])
def test_specs_load_and_nest(target):
    spec = rv._load_spec(ROOT / "research_artifacts" / "of3" / f"spec_{target}.json")
    c = json.loads((ROOT / "research_artifacts" / "of3" / f"spec_{target}.json").read_text())["candidates"]
    assert set(c["price_only"]) < set(c["AI_B_walls"]) < set(c["AI_C_walls_trades"])
    assert spec["prospective_start"] >= ex3.START


def test_records_load_under_the_frozen_evaluator(tmp_path):
    _flow(tmp_path / "f.db"); _alerts(tmp_path / "a.db")
    ex3.export(tmp_path / "a.db", tmp_path / "f.db", tmp_path / "out", start=OPEN)
    spec = rv._load_spec(ROOT / "research_artifacts" / "of3" / "spec_first6.json")
    spec["prospective_start"] = OPEN
    rows = rv.load_records(tmp_path / "out" / "first6.jsonl", spec)
    assert len(rows) == 1 and "trades.coinbase_imbalance_60s" in rows[0]["features"]
