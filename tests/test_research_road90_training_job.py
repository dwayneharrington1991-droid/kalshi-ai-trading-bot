"""Scheduled training job gates (R90-189): emergency stop, duplicate pass, eligibility, heartbeat."""
import json
import subprocess
import research_road90_training_job as J
import research_road90_eligibility as ELIG


import pytest


@pytest.fixture(autouse=True)
def _isolated_lock(monkeypatch, tmp_path):
    """Tests never touch the real training lock in the home folder (90189)."""
    monkeypatch.setattr(J, "LOCK", tmp_path / "isolated_training_job.lock")
    monkeypatch.setattr(J, "MARKER", tmp_path / "isolated_marker.json")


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


def test_stale_lock_from_a_dead_pass_is_recovered(monkeypatch, tmp_path):
    """Interruption recovery (90189): a lock left by a process that no longer exists must not block the next pass."""
    lock = tmp_path / "training_job.lock"
    lock.write_text("999999", encoding="utf-8")
    def stopped_process(command, **kwargs):
        assert command == ["tasklist", "/FI", "PID eq 999999", "/NH", "/FO", "CSV"]
        return subprocess.CompletedProcess(command, 0, "INFO: No tasks are running which match the specified criteria.")

    monkeypatch.setattr(subprocess, "run", stopped_process)
    monkeypatch.setattr(J, "LOCK", lock)
    monkeypatch.setattr(J, "HEARTBEAT", tmp_path / "hb.jsonl")
    monkeypatch.setattr(J, "OUT_DIR", tmp_path / "out")
    monkeypatch.setattr(ELIG, "emergency_stopped", lambda: False)
    monkeypatch.setattr(ELIG, "run", lambda **k: {"results": []})
    r = J.one_pass()
    assert r["status"] == "pass"
    assert not lock.exists()                         # released after the pass


def test_unreadable_lock_fails_closed(monkeypatch, tmp_path):
    lock = tmp_path / "training_job.lock"
    lock.write_bytes(b"\xff\xfe\x00not-a-pid")       # cannot be parsed as a PID: keep the lock, do not run
    monkeypatch.setattr(J, "LOCK", lock)
    monkeypatch.setattr(J, "HEARTBEAT", tmp_path / "hb.jsonl")
    monkeypatch.setattr(ELIG, "emergency_stopped", lambda: False)
    assert J.one_pass()["status"] == "skipped_duplicate"
