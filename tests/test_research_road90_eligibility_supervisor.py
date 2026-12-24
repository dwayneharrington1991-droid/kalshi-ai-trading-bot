"""Tests for the eligibility supervision loop. Uses temporary paths; never starts a background process."""
import pytest
import research_road90_eligibility as E
import research_road90_eligibility_supervisor as S


def _isolate(monkeypatch, tmp_path):
    rec = tmp_path / "rec"
    rec.mkdir(exist_ok=True)
    monkeypatch.setattr(E, "RECORDINGS", rec)
    monkeypatch.setattr(E, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(E, "PROTECTED", tmp_path / "protected.json")
    monkeypatch.setattr(E, "LOCK", tmp_path / "eligibility.lock")
    monkeypatch.setattr(E, "EMERGENCY_STOP", tmp_path / "ROAD90_STOP")
    return tmp_path


def test_runs_bounded_iterations_and_logs(tmp_path, monkeypatch):
    t = _isolate(monkeypatch, tmp_path)
    sleeps = []
    out = S.supervise(3, 5.0, log_path=t / "log.jsonl", sleep=sleeps.append)
    assert out == {"iterations_completed": 3, "stopped": None}
    assert len((t / "log.jsonl").read_text().splitlines()) == 3
    assert sleeps == [5.0, 5.0]          # no sleep after the last iteration


def test_emergency_stop_halts_before_any_iteration(tmp_path, monkeypatch):
    t = _isolate(monkeypatch, tmp_path)
    (t / "ROAD90_STOP").write_text("x", encoding="utf-8")
    out = S.supervise(5, 1.0, log_path=t / "log.jsonl", sleep=lambda s: None)
    assert out["iterations_completed"] == 0 and "emergency" in out["stopped"]
    assert not (t / "log.jsonl").exists()


def test_second_instance_is_refused(tmp_path, monkeypatch):
    t = _isolate(monkeypatch, tmp_path)
    fd = E.acquire_lock(t / "eligibility.lock")
    try:
        out = S.supervise(2, 1.0, log_path=t / "log.jsonl", sleep=lambda s: None)
        assert out["iterations_completed"] == 0 and "another instance" in out["stopped"]
    finally:
        E.release_lock(fd, t / "eligibility.lock")


def test_lock_released_after_each_iteration(tmp_path, monkeypatch):
    t = _isolate(monkeypatch, tmp_path)
    S.supervise(2, 1.0, log_path=t / "log.jsonl", sleep=lambda s: None)
    assert not (t / "eligibility.lock").exists()
