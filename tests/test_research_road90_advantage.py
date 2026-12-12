"""Advantage-testing pipeline (90217/90219/90220): fails closed on protected data; registration before predictions;
only post-registration, post-prediction outcomes count."""
import json
from datetime import datetime, timezone
import research_road90_advantage as A


def _c(**kw):
    base = dict(name="x", hypothesis="h", data_source="venues", discovery_start=1.0e9, discovery_end=1.0e9 + 10,
                target="FLIP_WARNING", horizons_s=[10, 15, 20], test_spec="directional + target-hit")
    base.update(kw)
    return A.Candidate(**base)


def test_discovery_refused_on_protected_data(tmp_path, monkeypatch):
    f = tmp_path / "pw.json"
    f.write_text(json.dumps([[1.0e9 - 100, 1.0e9 + 100]]))
    monkeypatch.setattr(A, "PROTECTED_FILE", f)
    assert A.discovery_allowed(1.0e9, 1.0e9 + 10) == (False, "overlaps_protected_window")


def test_evaluation_window_refused_regardless_of_file(tmp_path, monkeypatch):
    f = tmp_path / "pw.json"
    f.write_text(json.dumps([]))
    monkeypatch.setattr(A, "PROTECTED_FILE", f)
    t = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc).timestamp()
    assert A.discovery_allowed(t, t + 60) == (False, "overlaps_evaluation_window")
    before = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc).timestamp()
    assert A.discovery_allowed(before, before + 60) == (True, "eligible")


def test_unreadable_protection_file_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(A, "PROTECTED_FILE", tmp_path / "missing.json")
    assert A.discovery_allowed(1.0e9, 1.0e9 + 10)[0] is False


def test_register_refuses_incomplete_spec_and_writes_hash(tmp_path, monkeypatch):
    f = tmp_path / "pw.json"
    f.write_text(json.dumps([]))
    monkeypatch.setattr(A, "PROTECTED_FILE", f)
    reg = tmp_path / "reg.jsonl"
    assert A.register(_c(test_spec=""), reg)["status"] == "refused"
    out = A.register(_c(), reg)
    assert out["status"] == "registered" and len(out["spec_sha256"]) == 64
    assert json.loads(reg.read_text().splitlines()[0])["name"] == "x"


def test_only_post_registration_post_prediction_outcomes_count():
    preds = [
        {"id": 1, "made_at": 100.0, "horizon_s": 10, "direction_pred": 1, "target_hit_pred": True},   # before registration
        {"id": 2, "made_at": 210.0, "horizon_s": 10, "direction_pred": 1, "target_hit_pred": True},   # ok
        {"id": 3, "made_at": 220.0, "horizon_s": 10, "direction_pred": -1, "target_hit_pred": False}, # no outcome
        {"id": 4, "made_at": 230.0, "horizon_s": 10, "direction_pred": 1, "target_hit_pred": False},  # outcome too early
    ]
    outs = {2: {"observed_at": 215.0, "direction_actual": 1, "target_hit": True},
            4: {"observed_at": 229.0, "direction_actual": -1, "target_hit": False}}
    r = A.count_fresh(preds, outs, registered_at=200.0)
    assert r["used"] == 1 and r["directional_correct"] == 1 and r["target_hit_correct"] == 1
    assert r["excluded"] == {"before_registration": 1, "no_outcome": 1, "outcome_not_after_prediction": 1}


def test_data_reaching_protection_end_refused(tmp_path, monkeypatch):
    f = tmp_path / "pw.json"
    f.write_text(json.dumps([]))
    monkeypatch.setattr(A, "PROTECTED_FILE", f)
    end = datetime(2026, 12, 17, 18, 0, tzinfo=timezone.utc).timestamp()
    assert A.discovery_allowed(end - 60, end + 10)[0] is False
