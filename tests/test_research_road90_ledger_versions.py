"""Both ledger record formats: v1 (uuid ids, cccfe8e API) and v2 (sha256 records, 84a6487 API). Synthetic only."""
import pytest
import research_road90_ledger as L

FIELDS = dict(market="M1", side="yes", decision_t=100.0, horizon_s=180, target=0.65, model_id="m", probability=0.5)


def test_v2_round_trip_verifies_and_reads(tmp_path):
    p = tmp_path / "l.jsonl"
    rec = L.record_prediction(p, dict(FIELDS))
    L.record_outcome(p, rec["sha256"], {"status": "hit", "observed_through": 300.0})
    ok, problems = L.verify(p)
    assert ok and problems == []
    kinds = [r["kind"] for r in L.read(p)]
    assert kinds == ["prediction", "outcome"]


def test_v2_duplicate_outcome_refused(tmp_path):
    p = tmp_path / "l.jsonl"
    rec = L.record_prediction(p, dict(FIELDS))
    L.record_outcome(p, rec["sha256"], {"status": "hit", "observed_through": 300.0})
    with pytest.raises(L.LedgerRefused):
        L.record_outcome(p, rec["sha256"], {"status": "miss", "observed_through": 301.0})


def test_v2_tamper_detected_by_verify(tmp_path):
    p = tmp_path / "l.jsonl"
    L.record_prediction(p, dict(FIELDS))
    p.write_text(p.read_text(encoding="utf-8").replace('"probability": 0.5', '"probability": 0.9'), encoding="utf-8")
    ok, problems = L.verify(p)
    assert not ok and any("sha256 mismatch" in x for x in problems)


def test_v2_refuses_missing_fields(tmp_path):
    with pytest.raises(L.LedgerRefused):
        L.record_prediction(tmp_path / "l.jsonl", {"market": "M1"})


def test_v1_api_unchanged_and_mixed_file_verifies(tmp_path):
    p = tmp_path / "l.jsonl"
    pid = L.record_prediction(p, engine="e", market_ticker="M1", side="yes", decision_t=100.0, emitted_at=99.0,
                              probability=0.4, model_digest="ab" * 32, horizon_s=180)
    assert isinstance(pid, str)
    L.record_outcome(p, prediction_id=pid, outcome_t=200.0, outcome=1)
    rec = L.record_prediction(p, dict(FIELDS))
    L.record_outcome(p, rec["sha256"], {"status": "hit", "observed_through": 300.0})
    ok, problems = L.verify(p)
    assert ok, problems


def test_missing_file_verifies_empty(tmp_path):
    assert L.verify(tmp_path / "none.jsonl") == (True, [])
    assert L.read(tmp_path / "none.jsonl") == []


def test_v1_outcome_and_join_ignore_v2_rows_in_the_same_file(tmp_path):
    import research_road90_ledger as ledger

    path = tmp_path / "mixed.jsonl"
    pid = ledger.record_prediction(path, engine="C", market_ticker="M", side="yes",
                                   decision_t=100, emitted_at=100, probability=.4,
                                   model_digest="a" * 64, horizon_s=180)
    ledger.record_prediction(path, dict(market="M", side="yes", decision_t=110, horizon_s=180,
                                        target=.60, model_id="other"))
    ledger.record_outcome(path, prediction_id=pid, outcome_t=300, outcome="hit")
    assert ledger.joined(path)[0]["outcome"] == "hit"
    assert ledger.verify(path) == (True, [])
