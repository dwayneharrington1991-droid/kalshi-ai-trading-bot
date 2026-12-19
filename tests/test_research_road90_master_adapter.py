"""MASTER adapter on the REAL recorded master_shadow file (handoff/master_shadow_20261205.jsonl, read-only)."""
from pathlib import Path
import pytest
import research_road90_master_adapter as M
import research_road90_engine_a as A
import research_road90_engine_b as B
import research_road90_engine_interface as I

pytestmark = pytest.mark.skipif(not M.HANDOFF.exists(), reason="recorded master_shadow file not present")


@pytest.fixture(scope="module")
def sample():
    return M.run(limit=2000)


def test_real_rows_all_validate_and_preserve_receipts(sample):
    records, counts = sample
    assert counts["rows"] == 2000
    assert records, "no records emitted"
    for rec in records:
        rec.validate()
        assert rec.input_receipts == {"master_row": rec.decision_t}
        assert rec.emitted_at == rec.decision_t


def test_only_engines_a_and_b_are_emitted_with_production_digests(sample):
    records, _ = sample
    assert {r.engine_id for r in records} <= {"A", "B"}
    assert {r.model_digest for r in records if r.engine_id == "A"} == {A.MODEL_SHA256}
    assert {r.model_digest for r in records if r.engine_id == "B"} == {B.MODEL_SHA256}


def test_probabilities_equal_the_recorded_scores(sample):
    records, _ = sample
    row = next(M.read_rows(M.HANDOFF))
    for side_key, side in M.SIDE.items():
        s = row["sides"][side_key]
        for key, (eng, _, _) in M.MAP.items():
            score = s["scores"].get(key)
            matches = [r for r in M.emit_row(row, __import__("collections").Counter())
                       if r.engine_id == eng and r.side == side and r.engine_version.endswith(key)]
            assert len(matches) == 1
            if score is None:
                assert matches[0].abstain
            else:
                assert matches[0].probability == float(score)


def test_mom_and_flow_are_counted_not_emitted(sample):
    _, counts = sample
    assert counts["skipped_mom_not_an_engine_model"] > 0
    assert counts["skipped_flow_not_an_engine_model"] > 0
