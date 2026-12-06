"""MK1 scorer: prospective only, point-in-time quotes, costs with fee and slippage, fixed rules."""
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import mk1_status as mk  # noqa: E402


def _fixtures(tmp_path):
    a = sqlite3.connect(tmp_path / "sent.sqlite3")
    a.execute("CREATE TABLE openings (ticker, opens_at, generated_at, kind, combined, combined_up, challenger_up)")
    a.execute("CREATE TABLE outcomes7 (ticker, opens_at, outcome, seen_at)")
    a.execute("CREATE TABLE minute6 (ticker, opens_at, direction, up_ask, down_ask)")
    j = sqlite3.connect(tmp_path / "j.db")
    j.execute("CREATE TABLE opening_quote_snapshots (mode TEXT, ticker TEXT, observed_at TEXT, up_ask REAL, "
              "down_ask REAL, fee_multiplier REAL, up_ask_size REAL, down_ask_size REAL, up_bid REAL, "
              "PRIMARY KEY(mode, ticker, observed_at))")
    rows = [  # ticker, opens, combined, combined_up, ai2_up, outcome, up_ask, down_ask
        ("OLD", "2026-11-29T01:45:00+00:00", "UP", 0.70, 0.70, "UP", 0.40, 0.61),       # before the start: ignored
        ("A", "2026-11-29T02:00:00+00:00", "UP", 0.70, 0.52, "UP", 0.50, 0.51),        # edge 0.70-0.52=0.18 -> UP
        ("B", "2026-11-29T09:00:00+00:00", "DOWN", 0.40, 0.45, "UP", 0.45, 0.56),      # Europe: H2 abstains
        ("C", "2026-11-29T15:00:00+00:00", "WAIT", 0.52, 0.30, "DOWN", 0.55, 0.46),    # AI#2 edge DOWN 0.70-0.48
    ]
    for t, o, d, p, p2, y, ua, da in rows:
        gen = o.replace(":00+00:00", ":03+00:00")
        a.execute("INSERT INTO openings VALUES (?,?,?,?,?,?,?)", (t, o, gen, "READY", d, p, p2))
        a.execute("INSERT INTO outcomes7 VALUES (?,?,?,?)", (t, o, y, o))
        size = 0.0 if t == "C" else 50.0                                                # C: nothing at the DOWN ask
        j.execute("INSERT INTO opening_quote_snapshots VALUES (?,?,?,?,?,?,?,?,?)",
                  (mk.MODE, t, o.replace(":00+00:00", ":01+00:00"), ua, da, 1.0, 50.0, size, ua - 0.01))
        j.execute("INSERT INTO opening_quote_snapshots VALUES (?,?,?,?,?,?,?,?,?)",      # after the call: never used
                  (mk.MODE, t, o.replace(":00+00:00", ":30+00:00"), 0.99, 0.01, 1.0, 50.0, 50.0, 0.98))
    a.execute("INSERT INTO minute6 VALUES ('A','2026-11-29T02:00:00+00:00','UP',0.90,0.11)")
    a.execute("INSERT INTO minute6 VALUES ('C','2026-11-29T15:00:00+00:00','UP',0.20,0.81)")   # against market
    a.execute("INSERT INTO minute6 VALUES ('OLD','2026-11-29T01:45:00+00:00','UP',0.90,0.11)")
    a.commit(); j.commit()
    return tmp_path / "sent.sqlite3", tmp_path / "j.db"


def test_prospective_point_in_time_scoring(tmp_path):
    markets, r = mk.score(*_fixtures(tmp_path))
    assert markets == 3                                                   # OLD is before the registered start
    assert r["baseline_combined"]["trades"] == 2 and r["baseline_combined"]["right"] == 1
    assert r["H2_combined_skip_europe"]["trades"] == 1 and r["H2_combined_skip_europe"]["right"] == 1
    assert r["H1_combined_edge_08"]["trades"] == 1                        # only A clears the 0.08 margin
    assert r["H1_ai2_edge_08"]["trades"] == 0 and r["H1_ai2_edge_08"]["unfillable_thin_ask"] == 1   # C: no DOWN size
    assert r["_calibration_brier"]["kalshi_mid"][1] == 3
    assert r["baseline_minute6"]["trades"] == 2 and r["H3_minute6_defer_to_market"]["trades"] == 1
    # A: bought UP at the 0.50 ask (the later 0.99 quote is ignored): 1 - 0.50 - fee(0.50)=0.02 - 0.01 slippage
    assert r["H1_combined_edge_08"]["net_per_contract"] == pytest.approx(1 - 0.50 - 0.02 - 0.01)


def test_fee_matches_kalshi_quadratic_rounding():
    assert mk.fee(0.50) == 0.02 and mk.fee(0.90) == 0.01 and mk.fee(0.99) == 0.01


def test_value_needs_enough_trades_and_a_positive_interval():
    few = mk.summarise([("UP", 0.30, 1.0, "UP")] * 10)
    assert few["net_per_contract"] > 0 and few["shows_value"] is False   # below the 60-trade minimum
