"""Lightweight supervisor for the FLIP research workers (90286). RESEARCH ONLY. Never actionable.

Keeps the V0 monitor and the specialist feature recorder running. Every POLL_S it checks, for each worker:
  * process identity: which live processes have the worker's script in their command line (launcher and child count
    as one worker: a child whose parent also matches is not a second worker);
  * heartbeat freshness: the newest heartbeat line must be younger than STALE_S;
  * duplicates: more than one worker root is a duplicate; the newer root is stopped, by PID, after its command line is
    verified to name the worker's script.
A missing or stale worker is relaunched. Relaunch attempts are limited (MAX_RELAUNCHES in WINDOW_S); a worker that keeps
failing is reported as blocked, not relaunched in a loop. Stop file: ~/.kalshi-research/STOP_FLIP_SUPERVISOR.
Supervisor state: ~/.kalshi-research/flip_supervisor.json (its own lock: one supervisor at a time).

The supervisor never trades, never writes to the ledgers and never touches other processes.
"""
from __future__ import annotations

import calendar
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

HOME = Path(os.path.expanduser("~/.kalshi-research"))
STATE = HOME / "flip_supervisor.json"
STOP = HOME / "STOP_FLIP_SUPERVISOR"
LOG = HOME / "flip_supervisor_heartbeat.jsonl"
POLL_S = 60.0
STALE_S = 300.0            # both workers write a heartbeat every 60 s
MAX_RELAUNCHES = 3         # per worker, within WINDOW_S: then the worker is reported blocked
WINDOW_S = 900.0


def _beat(**fields):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **fields}) + "\n")


def list_python_processes() -> list[dict]:
    """[{pid, parent, cmd}] for python processes. Windows (PowerShell CIM) or POSIX (ps)."""
    if os.name == "nt":
        ps = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
              "Select-Object ProcessId,ParentProcessId,CommandLine | ConvertTo-Json -Compress")
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True).stdout
        data = json.loads(out) if out.strip() else []
        if isinstance(data, dict):
            data = [data]
        return [{"pid": int(d["ProcessId"]), "parent": int(d["ParentProcessId"] or 0), "cmd": d.get("CommandLine") or ""}
                for d in data]
    out = subprocess.run(["ps", "-eo", "pid=,ppid=,args="], capture_output=True, text=True).stdout
    rows = []
    for line in out.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) == 3 and "python" in parts[2]:
            rows.append({"pid": int(parts[0]), "parent": int(parts[1]), "cmd": parts[2]})
    return rows


def heartbeat_age(path: Path, now: float) -> float | None:
    """Seconds since the newest heartbeat line, or None if there is none."""
    try:
        last = path.read_text(encoding="utf-8").strip().splitlines()[-1]
        utc = json.loads(last)["utc"]
    except (OSError, IndexError, KeyError, ValueError):
        return None
    t = calendar.timegm(time.strptime(utc, "%Y-%m-%dT%H:%M:%SZ"))              # heartbeats are UTC
    return now - t


@dataclass
class Worker:
    name: str
    script: str                     # file name as it appears in the command line
    args: list[str]
    cwd: Path
    env: dict
    heartbeat: Path
    relaunches: list[float] = field(default_factory=list)
    blocked: str | None = None


def roots(processes: list[dict], script: str) -> list[dict]:
    """Worker roots: matching processes whose parent is not itself a matching process (launcher + child = one root)."""
    matching = [p for p in processes if script in p["cmd"] and "research_road90_flip_supervisor" not in p["cmd"]]
    pids = {p["pid"] for p in matching}
    return sorted([p for p in matching if p["parent"] not in pids], key=lambda p: p["pid"])


def _kill(pid: int, script: str, processes: list[dict]) -> bool:
    """Stop a process by PID only when its command line still names the worker's script."""
    proc = next((p for p in processes if p["pid"] == pid and script in p["cmd"]), None)
    if proc is None:
        return False
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
    else:
        os.kill(pid, 9)
    return True


def _launch(w: Worker) -> int:
    # 90310: worker output goes to append-only log files (it used to go to DEVNULL, so silent exits had no trace)
    log_dir = HOME / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    out = open(log_dir / f"{w.name}_supervised.out", "ab")
    err = open(log_dir / f"{w.name}_supervised.err", "ab")
    try:
        proc = subprocess.Popen([sys.executable, "-u", *w.args], cwd=str(w.cwd), env={**os.environ, **w.env},
                                stdout=out, stderr=err, creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
    finally:
        out.close()                       # the child keeps its own inherited handles
        err.close()
    return proc.pid


def step(workers: list[Worker], processes: list[dict], now: float, launch=_launch, kill=_kill) -> list[dict]:
    """One supervision pass. Returns the actions taken (also written to the log). Pure apart from launch and kill."""
    actions = []
    for w in workers:
        found = roots(processes, w.script)
        if len(found) > 1:                                              # duplicate: keep the oldest root
            for dup in found[1:]:
                if kill(dup["pid"], w.script, processes):
                    actions.append({"worker": w.name, "action": "stopped_duplicate", "pid": dup["pid"]})
            found = found[:1]
        age = heartbeat_age(w.heartbeat, now)
        healthy = bool(found) and age is not None and age < STALE_S
        if healthy:
            actions.append({"worker": w.name, "action": "ok", "pid": found[0]["pid"], "heartbeat_age_s": round(age, 1)})
            continue
        if found and (age is None or age >= STALE_S):                   # alive but silent: stop it, then relaunch
            kill(found[0]["pid"], w.script, processes)
            actions.append({"worker": w.name, "action": "stopped_stale", "pid": found[0]["pid"],
                            "heartbeat_age_s": None if age is None else round(age, 1)})
        w.relaunches = [t for t in w.relaunches if now - t < WINDOW_S]
        if len(w.relaunches) >= MAX_RELAUNCHES:
            w.blocked = f"{MAX_RELAUNCHES} relaunches within {int(WINDOW_S)} s; not relaunching in a loop"
            actions.append({"worker": w.name, "action": "blocked", "reason": w.blocked})
            continue
        pid = launch(w)
        w.relaunches.append(now)
        actions.append({"worker": w.name, "action": "launched", "pid": pid})
    return actions


def _supervisor_alive(pid: int, processes: list[dict]) -> bool:
    return any(p["pid"] == pid and "research_road90_flip_supervisor" in p["cmd"] for p in processes)


def default_workers() -> list[Worker]:
    wt21 = Path(__file__).resolve().parents[1]
    pr49 = Path(os.environ.get("ROAD94_PR49_WORKTREE", str(wt21.parent / "wt-road90-pr49")))
    return [
        Worker("v0_monitor", "research_road90_flip_monitor.py", ["scripts/research_road90_flip_monitor.py"], wt21, {},
               HOME / "flip_monitor_heartbeat.jsonl"),
        Worker("feature_recorder", "research_road94_flip_feature_recorder.py",
               ["scripts/research_road94_flip_feature_recorder.py"], pr49,
               {"ROAD90_MAIN_SCRIPTS": str(wt21 / "scripts"), "PYTHONPATH": "scripts;."},
               HOME / "flip_feature_recorder_heartbeat.jsonl"),
    ]


def main() -> int:
    HOME.mkdir(parents=True, exist_ok=True)
    me = os.getpid()
    prev = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    if prev.get("pid") and prev["pid"] != me and _supervisor_alive(prev["pid"], list_python_processes()):
        print(f"another supervisor is running (pid {prev['pid']}); exiting")
        return 0
    STATE.write_text(json.dumps({"pid": me, "started": time.time()}), encoding="utf-8")
    workers = default_workers()
    _beat(event="start", pid=me)
    try:
        while not STOP.exists():
            try:
                procs = list_python_processes()
                for a in step(workers, procs, time.time()):
                    _beat(event="action", **a)
                _beat(event="pass", pid=me, workers=[w.name for w in workers],
                      blocked=[w.name for w in workers if w.blocked])
            except Exception as exc:                 # the supervisor never dies on an ordinary failure
                _beat(event="error", reason=f"{type(exc).__name__}: {str(exc)[:160]}")
            time.sleep(POLL_S)
    finally:
        _beat(event="stop", pid=me)
        try:
            if json.loads(STATE.read_text(encoding="utf-8")).get("pid") == me:
                STATE.unlink()
        except (OSError, ValueError):
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
