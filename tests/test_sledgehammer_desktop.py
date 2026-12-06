import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import sledgehammer_desktop as dp  # noqa: E402


def _setup(tmp_path, monkeypatch, rc):
    monkeypatch.setattr(dp, "DATA", tmp_path)
    monkeypatch.setattr(dp, "LOG", tmp_path / "log")
    monkeypatch.setattr(dp, "resources", lambda: (50.0, 8.0))
    monkeypatch.setattr(dp.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, rc, "out", "boom: bad input"))
    return {"jobs": {}, "messages": []}


def test_failed_job_retries_once_then_reports(tmp_path, monkeypatch):
    st = _setup(tmp_path, monkeypatch, 1)
    for _ in range(3):
        dp.run_job(st, tmp_path, "freeze-joint-d5", ["x.py"], tmp_path / "a.json")
    assert st["jobs"]["freeze-joint-d5"]["status"] == "FAILED_FINAL" and st["jobs"]["freeze-joint-d5"]["tries"] == 2
    assert len(st["messages"]) == 1 and "failed twice" in st["messages"][0]["text"]


def test_missed_freeze_deadline_is_terminal_and_reported(tmp_path, monkeypatch):
    st = _setup(tmp_path, monkeypatch, 0)
    dp.run_job(st, tmp_path, "freeze-bid-d3", ["x.py"], tmp_path / "b.json", deadline=1)
    assert st["jobs"]["freeze-bid-d3"]["status"] == "MISSED" and "void" in st["messages"][0]["text"]


def test_low_resources_wait_without_running(tmp_path, monkeypatch):
    st = _setup(tmp_path, monkeypatch, 0)
    monkeypatch.setattr(dp, "resources", lambda: (1.0, 8.0))
    dp.run_job(st, tmp_path, "freeze-bid-d5", ["x.py"], tmp_path / "c.json")
    assert st["jobs"]["freeze-bid-d5"]["status"] == "WAITING_RESOURCES" and len(st["messages"]) == 1
