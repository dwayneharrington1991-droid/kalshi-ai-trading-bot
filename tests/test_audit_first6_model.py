import sqlite3

import pytest

from scripts.audit_first6_model import audit
from src.signals_display import first6


def test_shipped_first6_model_cannot_reach_up_cutoff_even_at_clip_bounds():
    report = audit()
    assert report["probability_up_outer_bounds"] == pytest.approx([.44200849, .46429221])
    assert report["intercept_only_probability_up"] == pytest.approx(.45312687)
    assert not report["up_reachable_within_clip_box"]
    assert report["down_reachable_within_clip_box"]


def test_read_only_model_version_audit_without_outcomes(tmp_path):
    ledger = tmp_path / "shadow.sqlite3"
    with sqlite3.connect(ledger) as db:
        db.execute("CREATE TABLE first6(p_up REAL, direction TEXT, version TEXT)")
        db.executemany("INSERT INTO first6 VALUES (?,?,?)", [
            (.4503, "WAIT", first6.VERSION), (.4556, "WAIT", first6.VERSION),
            (.9, "UP", first6.VERSION), (None, "WAIT", first6.VERSION),
            (.8, "UP", "unrelated"),
        ])
    original = ledger.read_bytes()
    result = audit(ledger)["stored_shadow_records"]
    assert result["counts"] == {"WAIT": 2, "UP": 1, "INVALID_PROBABILITY": 1}
    assert result["outside_parameter_bounds"] == 1 and result["call_mismatches"] == 0
    assert ledger.read_bytes() == original
