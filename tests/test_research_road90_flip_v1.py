"""FLIP V1 (90205): triggers, target and outcome definitions on synthetic data; no V0 outcomes used."""
import time
import pytest
import research_road90_flip_v1 as V1
import research_road90_ledger as LG


def test_trigger_fires_for_a_cheap_contract_rising_without_opposite_confirmation():
    r = V1.FlipV1Rule()
    r.update("KX-1", 0.0, 0.040, 0.050)                      # YES ask 5c
    c = r.update("KX-1", 5.0, 0.044, 0.056)                  # YES ask 5 -> 5.6c (+0.6c); NO ask flat
    assert c and c["side"] == "yes" and c["target_c"] == pytest.approx(8.6)


def test_no_trigger_above_ten_cents_or_when_already_appreciated():
    r = V1.FlipV1Rule()
    r.update("KX-2", 0.0, 0.14, 0.15)
    assert r.update("KX-2", 5.0, 0.15, 0.16) is None         # above 10c
    r2 = V1.FlipV1Rule()
    r2.update("KX-3", 0.0, 0.020, 0.030)
    assert r2.update("KX-3", 5.0, 0.060, 0.070) is None      # already +4c, not anticipation


def test_outcome_definitions():
    ask = [(0.0, 0.050), (5.0, 0.050), (7.0, 0.052), (12.0, 0.052), (30.0, 0.052)]
    bid = [(0.0, 0.045), (5.0, 0.045), (9.0, 0.050), (11.0, 0.080), (30.0, 0.080)]
    out = V1.classify(ask, bid, decision_t=5.0, horizon_s=10.0, entry_c=5.0, target_c=8.0, now=100.0)
    assert out["status"] == "attained" and out["anticipated"] is True
    miss = V1.classify(ask, [(0.0, 0.04), (30.0, 0.04)], 5.0, 10.0, 5.0, 8.0, now=100.0)
    assert miss["status"] == "incorrect"
    assert V1.classify(ask, bid, 5.0, 10.0, 5.0, 8.0, now=8.0)["status"] == "pending"


def test_v1_records_are_prospective_and_refuse_backfill(tmp_path):
    cand = {"side": "yes", "entry_ask_c": 5.0, "target_c": 8.0}
    now = time.time()
    recs = V1.record_v1(tmp_path / "v1.jsonl", "KX-1", now, cand, now=now + 0.5)
    assert [r["horizon_s"] for r in recs] == [10, 15, 20] and all(r["model_id"] == "flip_v1_rule" for r in recs)
    with pytest.raises(LG.LedgerRefused):
        V1.record_v1(tmp_path / "v1.jsonl", "KX-1", now, cand, now=now + 500)
    ok, probs = LG.verify(tmp_path / "v1.jsonl")
    assert ok, probs
