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
