"""Lock-owner liveness on POSIX uses signal 0 (never terminates). Covers the Linux CI path (90271)."""
import os
from pathlib import Path

import research_road90_eligibility as EL


def _posix(monkeypatch):
    monkeypatch.setattr(EL.os, "name", "posix")


def test_missing_pid_is_not_alive(monkeypatch, tmp_path):
    _posix(monkeypatch)
    lock = tmp_path / "l.lock"
    lock.write_text("999999", encoding="utf-8")

    def gone(pid, sig):
        assert sig == 0                       # existence probe only
        raise ProcessLookupError()
    monkeypatch.setattr(EL.os, "kill", gone)
    assert EL._lock_owner_alive(lock) is False


def test_running_pid_is_alive(monkeypatch, tmp_path):
    _posix(monkeypatch)
    lock = tmp_path / "l.lock"
    lock.write_text(str(os.getpid()), encoding="utf-8")
    monkeypatch.setattr(EL.os, "kill", lambda pid, sig: None)
    assert EL._lock_owner_alive(lock) is True


def test_permission_error_means_alive(monkeypatch, tmp_path):
    _posix(monkeypatch)
    lock = tmp_path / "l.lock"
    lock.write_text("1", encoding="utf-8")

    def denied(pid, sig):
        raise PermissionError()
    monkeypatch.setattr(EL.os, "kill", denied)
    assert EL._lock_owner_alive(lock) is True


def test_unreadable_lock_fails_closed(tmp_path):
    lock = tmp_path / "l.lock"
    lock.write_bytes(b"\xff\xfe")
    assert EL._lock_owner_alive(lock) is True


def test_windows_reused_pid_by_unrelated_process_is_stale():
    csv_out = '"Okta.Coordinator.Service.exe","5936","Services","0","2,132 K"\n'
    assert EL._is_python_pid_line(csv_out, 5936) is False


def test_windows_python_owner_is_alive():
    csv_out = '"python.exe","5936","Console","1","30,000 K"\n'
    assert EL._is_python_pid_line(csv_out, 5936) is True
    assert EL._is_python_pid_line('"pythonw.exe","5936","Console","1","30,000 K"\n', 5936) is True


def test_windows_absent_pid_is_not_alive():
    assert EL._is_python_pid_line('INFO: No tasks are running which match the specified criteria.\n', 5936) is False
