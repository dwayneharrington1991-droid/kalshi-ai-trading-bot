"""Scheduled training job gates (R90-189): emergency stop, duplicate pass, eligibility, heartbeat."""
import json
import research_road90_training_job as J
import research_road90_eligibility as ELIG


def test_emergency_stop_reads_no_data(monkeypatch, tmp_path):
    monkeypatch.setattr(J, "HEARTBEAT", tmp_path / "hb.jsonl")
    monkeypatch.setattr(ELIG, "emergency_stopped", lambda: True)
    called = {"run": 0}
    monkeypatch.setattr(ELIG, "run", lambda **k: called.__setitem__("run", called["run"] + 1) or {"results": []})
    assert J.one_pass()["status"] == "emergency_stop"
    assert called["run"] == 0


def test_no_eligible_data_fits_nothing_and_beats(monkeypatch, tmp_path):
    monkeypatch.setattr(J, "HEARTBEAT", tmp_path / "hb.jsonl")
    monkeypatch.setattr(J, "OUT_DIR", tmp_path / "out")
    monkeypatch.setattr(ELIG, "emergency_stopped", lambda: False)
    monkeypatch.setattr(ELIG, "run", lambda **k: {"results": [{"file": "x.jsonl", "eligible": False}]})
    monkeypatch.setattr(J, "ELIG", ELIG)
    r = J.one_pass()
    assert r["status"] == "pass" and r["training_status"] == "awaiting_data" and r["fitted"] is False
    lines = [json.loads(l) for l in (tmp_path / "hb.jsonl").read_text(encoding="utf-8").splitlines()]
    assert lines[-1]["event"] == "pass" and lines[-1]["eligible_files"] == 0


def test_second_pass_while_locked_is_skipped(monkeypatch, tmp_path):
    monkeypatch.setattr(J, "HEARTBEAT", tmp_path / "hb.jsonl")
    monkeypatch.setattr(ELIG, "emergency_stopped", lambda: False)

    def busy(path=None):
        raise RuntimeError("lock held by a live pass")

    monkeypatch.setattr(ELIG, "acquire_lock", busy)
    assert J.one_pass()["status"] == "skipped_duplicate"
