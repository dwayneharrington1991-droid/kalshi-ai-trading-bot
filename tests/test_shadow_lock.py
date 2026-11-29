"""Shadow lock: append-only, one line per market, only before the close, null (not zero) on incomplete inputs."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts")); sys.path.insert(0, str(ROOT / "research_artifacts" / "cand2"))
sklearn = pytest.importorskip("sklearn")
import shadow_lock as sl  # noqa: E402


def test_incomplete_inputs_are_null_with_a_reason_not_zero():
    class M:                                             # stand-in models: CAL1 identity, GBX1 unused
        pass
    out = sl.candidates({}, None, None, {"cal1": None, "gbx1": None})
    assert out["IND1"]["p_up"] is None and out["CAL1"]["p_up"] is None and out["GBX1"]["p_up"] is None
    assert "reason" in out["IND1"] and "reason" in out["CAL1"] and "order flow" in out["GBX1"]["reason"]


def test_locked_tickers_reads_the_append_only_log(tmp_path):
    p = tmp_path / "locks.jsonl"
    p.write_text(json.dumps({"ticker": "A"}) + "\n" + json.dumps({"ticker": "B"}) + "\n")
    assert sl.locked_tickers(p) == {"A", "B"}
    assert sl.locked_tickers(tmp_path / "missing.jsonl") == set()


def test_report_counts_only_first_lock_recorded_before_close(tmp_path):
    import shadow_lock_report as rep
    p = tmp_path / "locks.jsonl"
    rows = [{"ticker": "A", "recorded_at": "2026-11-29T07:16:00+00:00", "closes_at": "2026-11-29T07:30:00+00:00"},
            {"ticker": "A", "recorded_at": "2026-11-29T07:18:00+00:00", "closes_at": "2026-11-29T07:30:00+00:00"},
            {"ticker": "B", "recorded_at": "2026-11-29T07:31:00+00:00", "closes_at": "2026-11-29T07:30:00+00:00"}]
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))
    locks, late = rep.valid_locks(p)
    assert [r["ticker"] for r in locks] == ["A"] and locks[0]["recorded_at"].startswith("2026-11-29T07:16") and late == 1
