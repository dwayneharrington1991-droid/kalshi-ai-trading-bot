"""Engine F adapter on REAL local derivatives snapshots (read-only) plus a synthetic long store for the gate logic."""
import sqlite3
from pathlib import Path

import pytest
import research_road90_engine_f as F
import research_road90_engine_interface as I

REAL = Path(__file__).resolve().parents[2] / "research_r3" / "fit" / "derivatives.sqlite3"


def _store(path: Path, span_days: float):
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE deriv_snapshots(ts REAL, venue TEXT, mark REAL, index_px REAL, funding REAL)")
    t0 = 1_800_000_000.0
    for i, v in enumerate(("kraken", "deribit", "okx")):
        db.execute("INSERT INTO deriv_snapshots VALUES (?,?,?,?,?)", (t0, v, 1.0, 1.0, 0.0))
        db.execute("INSERT INTO deriv_snapshots VALUES (?,?,?,?,?)", (t0 + span_days * 86400, v, 1.0, 1.0, 0.0))
    db.commit(); db.close()


@pytest.mark.skipif(not REAL.exists(), reason="local research snapshot not present")
def test_real_snapshot_abstains_on_insufficient_history():
    cov = F.coverage(REAL)
    assert cov["rows"] > 0 and cov["days"] < F.MIN_DAYS
    decision = cov["newest"]
    out = F.emit(REAL, "KXBTC15M-TEST", "yes", decision_t=decision, emitted_at=decision + 0.1)
    assert out.abstain and out.abstain_reason == "insufficient_history" and out.probability is None
    assert out.engine_id == "F"
    assert out.input_receipts, "receipts expected"
    assert all(k.startswith("newest_") for k in out.input_receipts)
    assert {k.split("_", 1)[1].split("_")[0] for k in out.input_receipts} >= {"kraken", "deribit", "okx"}


def test_long_store_still_abstains_because_no_model_is_registered(tmp_path):
    p = tmp_path / "d.sqlite3"
    _store(p, span_days=6.0)
    cov = F.coverage(p)
    assert cov["days"] >= F.MIN_DAYS
    out = F.emit(p, "KXBTC15M-TEST", "yes", decision_t=cov["newest"], emitted_at=cov["newest"] + 0.1)
    assert out.abstain and out.abstain_reason == "no_registered_model"


def test_short_store_abstains_with_history_reason(tmp_path):
    p = tmp_path / "d.sqlite3"
    _store(p, span_days=2.0)
    out = F.emit(p, "KXBTC15M-TEST", "yes", decision_t=F.coverage(p)["newest"], emitted_at=F.coverage(p)["newest"] + 0.1)
    assert out.abstain and out.abstain_reason == "insufficient_history"


def test_receipts_never_exceed_the_decision_time(tmp_path):
    p = tmp_path / "d.sqlite3"
    _store(p, span_days=6.0)
    cov = F.coverage(p)
    decision = cov["oldest"] + 100.0  # before the newest rows
    out = F.emit(p, "KXBTC15M-TEST", "yes", decision_t=decision, emitted_at=decision + 0.1)
    assert all(v <= decision for v in out.input_receipts.values())
