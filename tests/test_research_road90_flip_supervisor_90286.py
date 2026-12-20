"""FLIP worker supervisor decisions (90286). Fake processes, fake launcher and fake killer: no real process is touched."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_road90_flip_supervisor as S  # noqa: E402

SCRIPT = "research_road90_flip_monitor.py"


def _hb(path: Path, age_s: float, now: float):
    path.write_text(__import__("json").dumps({"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - age_s))}) + "\n")


def _worker(tmp_path, age_s=None, now=1_000_000.0):
    hb = tmp_path / "hb.jsonl"
    if age_s is not None:
        _hb(hb, age_s, now)
    return S.Worker("v0", SCRIPT, [f"scripts/{SCRIPT}"], tmp_path, {}, hb)


class Recorder:
    def __init__(self):
        self.launched, self.killed = [], []

    def launch(self, w):
        self.launched.append(w.name)
        return 4242

    def kill(self, pid, script, processes):
        self.killed.append(pid)
        return True


def _proc(pid, parent, script=SCRIPT):
    return {"pid": pid, "parent": parent, "cmd": f"python scripts/{script}"}


def test_launcher_and_child_are_one_worker_root():
    procs = [_proc(10, 1), _proc(11, 10)]              # venv launcher 10 spawns base-python child 11
    assert [p["pid"] for p in S.roots(procs, SCRIPT)] == [10]


def test_two_independent_roots_are_a_duplicate():
    procs = [_proc(10, 1), _proc(20, 1)]
    assert [p["pid"] for p in S.roots(procs, SCRIPT)] == [10, 20]


def test_healthy_worker_is_left_alone(tmp_path):
    now = 1_000_000.0
    rec = Recorder()
    w = _worker(tmp_path, age_s=30, now=now)
    acts = S.step([w], [_proc(10, 1)], now, launch=rec.launch, kill=rec.kill)
    assert acts[0]["action"] == "ok" and rec.launched == [] and rec.killed == []


def test_dead_worker_is_launched_once(tmp_path):
    now = 1_000_000.0
    rec = Recorder()
    w = _worker(tmp_path, age_s=30, now=now)
    acts = S.step([w], [], now, launch=rec.launch, kill=rec.kill)
    assert [a["action"] for a in acts] == ["launched"] and rec.launched == ["v0"]


def test_duplicate_keeps_the_oldest_root(tmp_path):
    now = 1_000_000.0
    rec = Recorder()
    w = _worker(tmp_path, age_s=30, now=now)
    acts = S.step([w], [_proc(10, 1), _proc(20, 1)], now, launch=rec.launch, kill=rec.kill)
    assert rec.killed == [20] and rec.launched == []
    assert any(a["action"] == "stopped_duplicate" and a["pid"] == 20 for a in acts)


def test_silent_live_worker_is_stopped_then_relaunched(tmp_path):
    now = 1_000_000.0
    rec = Recorder()
    w = _worker(tmp_path, age_s=S.STALE_S + 60, now=now)
    acts = S.step([w], [_proc(10, 1)], now, launch=rec.launch, kill=rec.kill)
    assert rec.killed == [10] and rec.launched == ["v0"]
    assert [a["action"] for a in acts] == ["stopped_stale", "launched"]


def test_missing_heartbeat_on_a_live_worker_is_treated_as_stale(tmp_path):
    now = 1_000_000.0
    rec = Recorder()
    w = _worker(tmp_path, age_s=None, now=now)
    S.step([w], [_proc(10, 1)], now, launch=rec.launch, kill=rec.kill)
    assert rec.killed == [10] and rec.launched == ["v0"]


def test_repeated_failures_are_reported_blocked_not_looped(tmp_path):
    now = 1_000_000.0
    rec = Recorder()
    w = _worker(tmp_path, age_s=30, now=now)
    for i in range(S.MAX_RELAUNCHES):
        S.step([w], [], now + i, launch=rec.launch, kill=rec.kill)
    acts = S.step([w], [], now + S.MAX_RELAUNCHES, launch=rec.launch, kill=rec.kill)
    assert acts[0]["action"] == "blocked" and w.blocked
    assert len(rec.launched) == S.MAX_RELAUNCHES


def test_heartbeat_age_is_read_as_utc(tmp_path):
    hb = tmp_path / "hb.jsonl"
    _hb(hb, 45.0, time.time())
    assert 40.0 < S.heartbeat_age(hb, time.time()) < 60.0
