"""Silent-feed watchdog test for the research supervisor. Uses a stub child and temporary state only.

The stub recorder is a real child process. In the silent case it never reports a market message, so the
supervisor must kill and restart it. In the healthy case it reports market messages continuously and must not
be restarted.
"""
import importlib.util
import json
import sys
import threading
import time
from pathlib import Path

import pytest

SUP = Path(__file__).resolve().parents[1] / "scripts" / "research_road90_ws_supervisor.py"

SILENT_STUB = "import time\nwhile True:\n    time.sleep(0.2)\n"
HEALTHY_STUB = (
    "import json, time, pathlib, sys\n"
    "hb = pathlib.Path(sys.argv[-1])\n"
    "while True:\n"
    "    hb.write_text(json.dumps({'last_market_message': time.time()}))\n"
    "    time.sleep(0.1)\n"
)


def _load(tmp_path, monkeypatch, stub_source):
    spec = importlib.util.spec_from_file_location("sup", SUP)
    sup = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sup)
    state = tmp_path / "state"
    state.mkdir()
    stub = tmp_path / "stub_recorder.py"
    stub.write_text(stub_source, encoding="utf-8")
    monkeypatch.setattr(sup, "KEY_DIR", state)
    monkeypatch.setattr(sup, "STOP", state / "STOP_RECORDER")
    monkeypatch.setattr(sup, "LOG", state / "logs" / "supervisor.log")
    monkeypatch.setattr(sup, "HEARTBEAT", state / "recorder_heartbeat.json")
    monkeypatch.setattr(sup, "RECORDER", stub)
    monkeypatch.setattr(sup, "PROGRESS_SECONDS", 1.5)
    monkeypatch.setattr(sup, "POLL_SECONDS", 0.2)
    monkeypatch.setattr(sup, "BASE_DELAY_SECONDS", 0.1)
    monkeypatch.setattr(sup, "FAST_FAIL_SECONDS", 0)
    monkeypatch.setattr(sup, "STOP_GRACE_SECONDS", 2)
    # Healthy stub needs the heartbeat path as argv; silent stub ignores it.
    monkeypatch.setattr(sup.subprocess, "Popen", _popen_with_hb(sup.subprocess.Popen, state / "recorder_heartbeat.json"))
    return sup, state


def _popen_with_hb(real_popen, hb):
    def popen(args, **kw):
        return real_popen(args + [str(hb)], **kw)
    return popen


def _stop_after(sup, seconds):
    def go():
        time.sleep(seconds)
        sup.STOP.write_text("stop", encoding="utf-8")
    t = threading.Thread(target=go, daemon=True)
    t.start()
    return t


def test_silent_feed_is_restarted_by_watchdog(tmp_path, monkeypatch):
    sup, state = _load(tmp_path, monkeypatch, SILENT_STUB)
    _stop_after(sup, 6)
    sup._run()
    log = sup.LOG.read_text(encoding="utf-8")
    assert log.count("start recorder") >= 2, log
    assert "restarting recorder" in log, log


def test_healthy_feed_is_not_restarted(tmp_path, monkeypatch):
    sup, state = _load(tmp_path, monkeypatch, HEALTHY_STUB)
    _stop_after(sup, 4)
    sup._run()
    log = sup.LOG.read_text(encoding="utf-8")
    assert log.count("start recorder") == 1, log
    assert "restarting recorder" not in log, log


def test_transient_heartbeat_read_error_does_not_count_as_silence(tmp_path, monkeypatch):
    """Regression: a single unreadable heartbeat (mid-rewrite) used to fall back to the start time and
    kill a healthy recorder once the progress window passed."""
    sup, state = _load(tmp_path, monkeypatch, HEALTHY_STUB)
    sup._last_good_heartbeat = None
    hb = state / "recorder_heartbeat.json"
    now = time.time()
    hb.write_text(json.dumps({"last_market_message": now}), encoding="utf-8")
    assert abs(sup.newest_output_mtime(now - 100) - now) < 1e-3
    hb.write_text("{", encoding="utf-8")  # transient unreadable state
    assert abs(sup.newest_output_mtime(now - 100) - now) < 1e-3  # keeps last good value, not start time


def test_no_heartbeat_ever_falls_back_to_start_time(tmp_path, monkeypatch):
    sup, state = _load(tmp_path, monkeypatch, HEALTHY_STUB)
    sup._last_good_heartbeat = None
    since = time.time() - 50
    assert sup.newest_output_mtime(since) == since


def test_stop_file_ends_a_healthy_running_recorder(tmp_path, monkeypatch):
    """Regression: STOP was only checked after the child exited, so a healthy recorder never stopped."""
    sup, state = _load(tmp_path, monkeypatch, HEALTHY_STUB)
    _stop_after(sup, 2)
    t0 = time.time()
    sup._run()
    elapsed = time.time() - t0
    log = sup.LOG.read_text(encoding="utf-8")
    assert elapsed < 20, f"supervisor did not return promptly ({elapsed:.1f}s)\n{log}"
    assert "waiting for recorder to flush" in log, log
    assert "recorder did not exit" in log, log  # healthy stub ignores the stop file, so the grace period ends in a kill


GRACEFUL_STUB = (
    "import json, time, pathlib, sys\n"
    "hb = pathlib.Path(sys.argv[-1])\n"
    "stop = hb.parent / 'STOP_RECORDER'\n"
    "while not stop.exists():\n"
    "    hb.write_text(json.dumps({'last_market_message': time.time()}))\n"
    "    time.sleep(0.1)\n"
    "time.sleep(1.0)  # simulated flush of buffered records before exit\n"
    "(hb.parent / 'flushed.marker').write_text('ok')\n"
)


def test_stop_file_lets_recorder_flush_before_exit(tmp_path, monkeypatch):
    sup, state = _load(tmp_path, monkeypatch, GRACEFUL_STUB)
    monkeypatch.setattr(sup, "STOP_GRACE_SECONDS", 15)
    _stop_after(sup, 2)
    sup._run()
    log = sup.LOG.read_text(encoding="utf-8")
    assert (state / "flushed.marker").exists(), "recorder was killed before its final flush"
    assert "waiting for recorder to flush" in log, log
    assert "killing" not in log, log
