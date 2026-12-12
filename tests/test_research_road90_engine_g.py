"""Engine G adapter on a SYNTHETIC ledger that copies the scanner's events schema (software correctness only)."""
import json
import sqlite3
import numpy as np
import pytest
import research_road90_engine_g as G

BOOK = "XEX_TOX_SHADOW"


def _ledger(n, seed=1, slope=1.0):
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE events(id INTEGER PRIMARY KEY, book TEXT, kind TEXT, price REAL, ticker TEXT, net REAL, detail TEXT)")
    rng = np.random.default_rng(seed)
    for i in range(n):
        p = float(rng.uniform(0.5, 0.9))
        win = rng.uniform() < 1 / (1 + np.exp(-slope * (np.log(p / (1 - p)))))
        db.execute("INSERT INTO events(id,book,kind,price,ticker,net,detail) VALUES (?,?,?,?,?,?,?)",
                   (i * 2 + 1, BOOK, "SHADOW_TOX_SIGNAL", 0.6, f"T{i % 30}", None, json.dumps({"p_rise": p})))
        db.execute("INSERT INTO events(id,book,kind,price,ticker,net,detail) VALUES (?,?,?,?,?,?,?)",
                   (i * 2 + 2, BOOK, "SHADOW_TOX_EXIT", 0.62, f"T{i % 30}", 0.02 if win else -0.03,
                    json.dumps({"signal_id": i * 2 + 1})))
    db.commit()
    return db


def test_pairing_drops_unmatched_and_signals_without_p():
    db = _ledger(5)
    db.execute("INSERT INTO events(id,book,kind,price,ticker,net,detail) VALUES (99,?, 'SHADOW_TOX_EXIT',0.6,'X',0.01,?)",
               (BOOK, json.dumps({"signal_id": 12345})))
    db.execute("INSERT INTO events(id,book,kind,price,ticker,net,detail) VALUES (98,?, 'SHADOW_TOX_SIGNAL',0.6,'X',NULL,?)",
               (BOOK, json.dumps({})))
    rows = G.pairs(db, BOOK, "SHADOW_TOX_SIGNAL", "SHADOW_TOX_EXIT")
    assert len(rows) == 5


def test_below_gate_abstains():
    db = _ledger(50)
    out = G.emit(db, BOOK, "SHADOW_TOX_SIGNAL", "SHADOW_TOX_EXIT", 0.7, "KXBTC15M-TEST", "yes",
                 decision_t=1000.0, emitted_at=1000.1, newest_signal_t=999.5)
    assert out.abstain and out.abstain_reason == "insufficient_calibration_sample"


def test_platt_recovers_a_known_monotone_mapping():
    rng = np.random.default_rng(3)
    p = rng.uniform(0.2, 0.8, 4000)
    y = rng.uniform(size=4000) < 1 / (1 + np.exp(-(1.5 * np.log(p / (1 - p)) + 0.3)))
    a, b = G.fit_platt(p, y)
    assert 1.2 < a < 1.8 and 0.1 < b < 0.5


def test_calibrated_output_is_monotone_when_slope_is_positive():
    db = _ledger(400, slope=1.0)
    lo = G.emit(db, BOOK, "SHADOW_TOX_SIGNAL", "SHADOW_TOX_EXIT", 0.55, "T", "yes", 1000.0, 1000.1, 999.5).probability
    hi = G.emit(db, BOOK, "SHADOW_TOX_SIGNAL", "SHADOW_TOX_EXIT", 0.85, "T", "yes", 1000.0, 1000.1, 999.5).probability
    assert 0.0 <= lo <= 1.0 and 0.0 <= hi <= 1.0 and hi > lo


def test_real_ledger_is_required_and_not_present_here(tmp_path):
    db = sqlite3.connect(tmp_path / "empty.sqlite3")
    db.execute("CREATE TABLE events(id INTEGER, book TEXT, kind TEXT, price REAL, ticker TEXT, net REAL, detail TEXT)")
    assert G.pairs(db, BOOK, "SHADOW_TOX_SIGNAL", "SHADOW_TOX_EXIT") == []
