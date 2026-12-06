import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import registry_fingerprints as rf  # noqa: E402


def test_closure_is_transitive_and_line_ending_independent(tmp_path, monkeypatch):
    s = tmp_path / "scripts"
    s.mkdir()
    (s / "a.py").write_bytes(b"import b\nimport json\n")
    (s / "b.py").write_bytes(b"from c import X\r\n")
    (s / "c.py").write_bytes(b"X = 1\n")
    (s / "unused.py").write_bytes(b"")
    monkeypatch.setattr(rf, "ROOT", tmp_path)
    monkeypatch.setattr(rf, "SCRIPTS", s)
    got = rf.closure(["a"])
    assert set(got) == {"scripts/a.py", "scripts/b.py", "scripts/c.py"}
    (s / "b.py").write_bytes(b"from c import X\n")
    assert rf.closure(["a"]) == got                       # CRLF vs LF: same fingerprint
    (s / "c.py").write_bytes(b"X = 2\n")
    plan = {"dependency_fingerprints": {"entries": ["a"], "files": got}}
    with pytest.raises(SystemExit, match="drift"):
        rf.verify(plan)


def test_real_registered_tools_reach_the_policy_module():
    files = rf.closure(["research_joint_bid"])
    assert "scripts/telegram_policy.py" in files and "scripts/research_bid_intervals.py" in files
