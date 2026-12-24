"""Incremental FLIP outcome scoring for the specialist feature recorder (90286). Research tests only.

Temporary ledgers only. The real prospective ledgers are never touched by these tests."""
import json
import os
import sys
from pathlib import Path

import pytest

MAIN = os.environ.get("ROAD90_MAIN_SCRIPTS")
if MAIN is None:
    pytest.skip("requires the separate V0 monitor checkout via ROAD90_MAIN_SCRIPTS", allow_module_level=True)
MAIN = Path(MAIN)
if not (MAIN / "research_road90_flip_monitor.py").is_file():
    raise ValueError("ROAD90_MAIN_SCRIPTS does not contain the V0 monitor")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
os.environ["ROAD90_MAIN_SCRIPTS"] = str(MAIN)

FR = pytest.importorskip("research_road94_flip_feature_recorder", reason="needs main-branch V0 monitor at ROAD90_MAIN_SCRIPTS")

TK = "KXBTC15M-26DEC191500-00"            # closes 2026-12-19 20:00 UTC (fail-closed parser in the main-branch shadow scorer)
CLOSE = FR.FM.SS.market_close_epoch(TK)


@pytest.fixture
def mon(tmp_path):
    return FR.FeatureMonitor(record_dir=tmp_path, ledger=tmp_path / "f.jsonl",
                             features=tmp_path / "features.jsonl", outcomes=tmp_path / "outcomes.jsonl")


def _rows(path):
    return [json.loads(x) for x in Path(path).read_text().splitlines()] if Path(path).exists() else []


def _decide(m, t0, side="UP", ask=0.10, bid=0.09):
    m._write(TK, side, t0, ask, bid, [0.0] * 16, now=t0)


def test_only_matured_horizons_are_written_and_the_rest_stay_pending(mon):
    t0 = CLOSE - 900 + 100.0
    _decide(mon, t0, "UP", ask=0.10)
    mon._advance_outcomes(TK, t0 + 5.2, {"ub": 0.12, "db": 0.0})      # only horizon 5 has matured
    rows = _rows(mon.outcomes_path)
    assert [r["horizon_s"] for r in rows] == [5]
    assert rows[0]["lag_s"] == pytest.approx(0.2, abs=1e-3)
    assert mon.pending_outcomes() == len(FR.HORIZONS) - 1


def test_bid_gross_and_modeled_slippage(mon):
    t0 = CLOSE - 900 + 100.0
    _decide(mon, t0, "UP", ask=0.10)
    mon._advance_outcomes(TK, t0 + 5.0, {"ub": 0.12, "db": 0.0})
    rows = [r for r in _rows(mon.outcomes_path) if r["horizon_s"] == 5]
    assert len(rows) == 1
    r = rows[0]
    assert r["status"] == "scored"
    assert r["appreciation_gross"] == pytest.approx(0.02)
    # 90287: both fills pay the slippage (entry at ask + s, exit at bid - s), so the round trip costs 2 * s
    assert r["appreciation_round_trip_after_slippage"] == pytest.approx(0.02 - 0.010)
    assert r["entry_fill_modeled"] == pytest.approx(0.105)
    assert r["exit_fill_modeled"] == pytest.approx(0.115)
    assert r["round_trip_slippage"] == pytest.approx(0.010)
    assert r["fee_status"] == "unverified_official_schedule_not_retrieved"
    assert r["fee_entry"] is None and r["fee_exit"] is None and r["appreciation_after_fees"] is None
    assert r["model_id"] == "flip_specialist_outcomes_v2"
    assert r["lag_s"] == pytest.approx(0.0, abs=1e-6)


def test_late_quote_is_a_data_gap_not_a_score(mon):
    t0 = CLOSE - 900 + 100.0
    _decide(mon, t0, "DOWN", ask=0.08)
    # at t0+17: horizon 5 is 12 s late, horizon 10 is 7 s late (both > MAX_LAG_S=5), horizon 15 is 2 s late (scored)
    mon._advance_outcomes(TK, t0 + 17.0, {"ub": 0.0, "db": 0.09})
    by_h = {r["horizon_s"]: r for r in _rows(mon.outcomes_path)}
    assert by_h[5]["status"] == "late_gap" and by_h[5]["appreciation_gross"] is None
    assert by_h[10]["status"] == "late_gap" and by_h[10]["appreciation_gross"] is None
    assert by_h[15]["status"] == "scored"
    assert by_h[15]["appreciation_gross"] == pytest.approx(0.01)       # DOWN uses the NO bid (db) vs the NO ask


def test_non_rebound_is_recorded_as_scored_with_negative_move(mon):
    t0 = CLOSE - 900 + 100.0
    _decide(mon, t0, "UP", ask=0.12)
    mon._advance_outcomes(TK, t0 + 10.0, {"ub": 0.09, "db": 0.0})
    row = [r for r in _rows(mon.outcomes_path) if r["horizon_s"] == 10][0]
    assert row["status"] == "scored" and row["appreciation_gross"] == pytest.approx(-0.03)


def test_expiry_settles_pending_with_reason_and_keeps_them_unresolved(mon):
    t0 = CLOSE - 60.0
    _decide(mon, t0, "UP", ask=0.10)                                   # 120 s horizon falls after close
    mon._finalize_market(TK, CLOSE)
    by_h = {r["horizon_s"]: r for r in _rows(mon.outcomes_path)}
    assert by_h[120]["status"] == "beyond_expiry"
    assert by_h[120]["appreciation_gross"] is None
    assert by_h[5]["status"] == "no_observation_before_close"
    assert mon.pending_outcomes() == 0


def test_catch_up_low_price_state_is_refused_not_recorded(mon):
    import research_road90_book as BK
    t = CLOSE - 900 + 100.0
    book = BK.Book(TK)
    book.apply_snapshot({"market_ticker": TK, "yes_dollars_fp": [["0.10", "100"]],
                         "no_dollars_fp": [["0.88", "100"]], "clock": 1}, t)   # UP ask 0.12: a low-price state
    mon.books[TK] = book
    mon._evaluate(TK, t, now=t + 100.0)                                       # 100 s late: catch-up, not prospective
    assert mon.feature_counts.get("refused_catchup") == 1
    assert mon.feature_counts["recorded"] == 0
    assert not mon.features_path.exists()


def test_heartbeat_counter_names_do_not_collide(mon):
    # A duplicate key once raised TypeError inside the heartbeat and stopped the recorder (90286).
    assert not (set(mon.counts) & set(mon.feature_counts))


def test_pending_state_is_bounded_by_decisions_not_history(mon):
    t0 = CLOSE - 900 + 100.0
    for i in range(50):
        _decide(mon, t0 + i * 1.0, "UP", ask=0.10)
    assert mon.pending_outcomes() == 50 * len(FR.HORIZONS)
    mon._advance_outcomes(TK, t0 + 1000.0, {"ub": 0.1, "db": 0.0})    # all horizons reached
    assert mon.pending_outcomes() == 0


def test_constant_target_feature_is_removed_from_recorded_vector(mon):
    # 90287: causal_features index 3 was target - ask (always 0). The recorded vector must not contain it.
    t0 = CLOSE - 900 + 100.0
    vec = [float(i) for i in range(16)]
    mon._write(TK, "UP", t0, 0.10, 0.09, vec, now=t0)
    rec = _rows(mon.features_path)[0]
    assert len(rec["features"]) == 15
    assert 3.0 not in rec["features"]
    assert rec["features"] == [0.0, 1.0, 2.0] + [float(i) for i in range(4, 16)]
    assert len(rec["feature_names"]) == len(rec["features"])
    assert rec["model_id"] == "flip_specialist_features_v2"
