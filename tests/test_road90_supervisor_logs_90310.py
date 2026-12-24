"""COMMAND 90310: supervised worker output is kept in log files, not discarded (synthetic launch, no process started)."""
import subprocess
from pathlib import Path

import scripts.research_road90_flip_supervisor as S


def test_launch_writes_worker_output_to_log_files(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "HOME", tmp_path)
    seen = {}

    class FakeProc:
        pid = 4242

    def fake_popen(args, **kw):
        seen.update(kw)
        return FakeProc()

    monkeypatch.setattr(S.subprocess, "Popen", fake_popen)
    w = S.Worker("v0_monitor", "x.py", ["scripts/x.py"], Path("."), {}, tmp_path / "hb.jsonl")
    assert S._launch(w) == 4242
    assert seen["stdout"] is not subprocess.DEVNULL and seen["stderr"] is not subprocess.DEVNULL
    assert Path(seen["stdout"].name) == tmp_path / "logs" / "v0_monitor_supervised.out"
    assert Path(seen["stderr"].name) == tmp_path / "logs" / "v0_monitor_supervised.err"
    assert seen["stdout"].closed and seen["stderr"].closed      # parent handles closed after launch
