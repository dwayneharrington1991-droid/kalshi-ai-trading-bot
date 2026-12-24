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


WAIT_TEXT = "Hosted CI on the final commit [WAITING FOR EXTERNAL RESULT: GitHub run 48939156747 tests job; interval=900s]"
WAIT_LINE = "- [ ] " + WAIT_TEXT + "\n"


def _gate_paths(g, monkeypatch, tmp_path):
    state = tmp_path / "state"
    monkeypatch.setattr(g, "STATE", state)
    monkeypatch.setattr(g, "COUNTER", state / "count.txt")
    monkeypatch.setattr(g, "LOG", state / "log.txt")
    monkeypatch.setattr(g, "WAITING_STATE", state / "waiting.json")
    monkeypatch.setattr(g, "EMERGENCY_STOP", tmp_path / "no-stop")


def test_waiting_item_is_due_on_first_check_and_not_ready(tmp_path, monkeypatch):
    g = _hook(tmp_path, monkeypatch, WAIT_LINE)
    ready, due, pending = g.classify(1000.0, {})
    assert ready == [] and len(due) == 1 and pending == []


def test_waiting_item_is_pending_inside_its_interval(tmp_path, monkeypatch):
    g = _hook(tmp_path, monkeypatch, WAIT_LINE)
    key = g._key(WAIT_TEXT)
    ready, due, pending = g.classify(1000.0 + 100, {key: 1000.0})
    assert ready == [] and due == [] and len(pending) == 1


def test_waiting_item_is_due_again_after_its_interval(tmp_path, monkeypatch):
    g = _hook(tmp_path, monkeypatch, WAIT_LINE)
    key = g._key(WAIT_TEXT)
    ready, due, pending = g.classify(1000.0 + 901, {key: 1000.0})
    assert len(due) == 1 and pending == []


def test_interval_is_clamped(tmp_path, monkeypatch):
    line = "a job [WAITING FOR EXTERNAL RESULT: some named run here; interval=5s]"
    g = _hook(tmp_path, monkeypatch, "- [ ] " + line + "\n")
    key = g._key(line)
    assert g.classify(1000.0 + 299, {key: 1000.0})[2] != []   # still pending: clamped up to 300 s
    assert g.classify(1000.0 + 300, {key: 1000.0})[1] != []


def test_malformed_waiting_tag_stays_executable(tmp_path, monkeypatch):
    g = _hook(tmp_path, monkeypatch, "- [ ] job [WAITING FOR EXTERNAL RESULT: x]\n")
    ready, due, pending = g.classify(1000.0, {})
    assert ready and due == [] and pending == []


def test_executable_work_outranks_a_due_waiting_item(tmp_path, monkeypatch, capsys):
    g = _hook(tmp_path, monkeypatch,
              WAIT_LINE + "- [ ] implement the next detector\n")
    _gate_paths(g, monkeypatch, tmp_path)
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO("{}"))
    assert g.main() == 0
    out = capsys.readouterr().out
    assert "implement the next detector" in out and "WAITING FOR EXTERNAL RESULT" not in out


def test_due_waiting_blocks_once_then_is_quiet_for_its_interval(tmp_path, monkeypatch, capsys):
    import io
    import time as _time
    g = _hook(tmp_path, monkeypatch, WAIT_LINE)
    _gate_paths(g, monkeypatch, tmp_path)
    clock = {"t": 5000.0}
    monkeypatch.setattr(_time, "time", lambda: clock["t"])
    monkeypatch.setattr("sys.stdin", io.StringIO("{}"))
    g.main()
    first = capsys.readouterr().out
    assert "WAITING FOR EXTERNAL RESULT" in first and '"block"' in first
    clock["t"] = 5100.0                     # inside the 900 s interval: must stay quiet
    monkeypatch.setattr("sys.stdin", io.StringIO("{}"))
    g.main()
    assert capsys.readouterr().out == ""
    clock["t"] = 6000.0                     # interval elapsed: one more bounded check
    monkeypatch.setattr("sys.stdin", io.StringIO("{}"))
    g.main()
    assert "WAITING FOR EXTERNAL RESULT" in capsys.readouterr().out




def test_stable_id_key_survives_status_text_edits():
    import importlib.util
    spec = importlib.util.spec_from_file_location("gate", Path(__file__).resolve().parent.parent / ".claude/hooks/road90_stop_gate.py")
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    a = "[R90-777] Some item. [WAITING FOR EXTERNAL RESULT: first status text here; interval=900s]"
    b = "[R90-777] Some item. [WAITING FOR EXTERNAL RESULT: a completely different status text; interval=900s]"
    assert gate._key(a) == gate._key(b) == "R90-777"
    assert gate._key("no id here at all") != gate._key("no id here at all!")
