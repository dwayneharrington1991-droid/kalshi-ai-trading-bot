"""A transient file lock on the Coinbase status file must not kill the collector (90270)."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import crossmarket_service as CS  # noqa: E402


def test_status_write_survives_transient_lock(tmp_path, monkeypatch):
    target = tmp_path / "crossmarket_latest.json"
    monkeypatch.setattr(CS, "STATUS", target)
    real_replace = os.replace
    calls = {"n": 0}

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise PermissionError("locked by reader")
        return real_replace(src, dst)

    monkeypatch.setattr(CS.os, "replace", flaky)
    monkeypatch.setattr(CS.time, "sleep", lambda s: None)
    assert CS.write_status_safely({"ok": 1}) is True
    assert calls["n"] == 3
    assert target.read_text() == '{"ok": 1}'


def test_status_write_gives_up_without_raising(tmp_path, monkeypatch):
    monkeypatch.setattr(CS, "STATUS", tmp_path / "crossmarket_latest.json")

    def always_locked(src, dst):
        raise PermissionError("locked")

    monkeypatch.setattr(CS.os, "replace", always_locked)
    monkeypatch.setattr(CS.time, "sleep", lambda s: None)
    assert CS.write_status_safely({"ok": 2}, attempts=3) is False
