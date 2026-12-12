"""Tests for the ROAD TO 90 Stop gate subtask counting. Uses temporary queue files only."""
import importlib.util
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / ".claude" / "hooks" / "road90_stop_gate.py"


def _hook(tmp_path, monkeypatch, text):
    spec = importlib.util.spec_from_file_location("gate", HOOK)
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    q = tmp_path / "queue.md"
    q.write_text(text, encoding="utf-8")
    monkeypatch.setattr(gate, "QUEUE", q)
    return gate


def test_unchecked_subtask_is_executable(tmp_path, monkeypatch):
    g = _hook(tmp_path, monkeypatch, "## X\n- [x] done\n- [ ] do the next thing\n")
    assert g.ready_items() == ["do the next thing"]


def test_all_checked_means_nothing_to_do(tmp_path, monkeypatch):
    g = _hook(tmp_path, monkeypatch, "## X\n- [x] done\n- [x] also done\n")
    assert g.ready_items() == []


def test_header_label_alone_does_not_count(tmp_path, monkeypatch):
    g = _hook(tmp_path, monkeypatch, "- READY TO EXECUTE — a header\n- IN PROGRESS — another header\n")
    assert g.ready_items() == []


def test_named_awaiting_data_excludes_subtask(tmp_path, monkeypatch):
    g = _hook(tmp_path, monkeypatch,
              "- [ ] validate [AWAITING DATA: a registered fresh cohort with venue close times]\n")
    assert g.ready_items() == []


def test_vague_tag_does_not_exclude(tmp_path, monkeypatch):
    g = _hook(tmp_path, monkeypatch, "- [ ] validate [BLOCKED: later]\n")
    assert g.ready_items() == ["validate [BLOCKED: later]"]
