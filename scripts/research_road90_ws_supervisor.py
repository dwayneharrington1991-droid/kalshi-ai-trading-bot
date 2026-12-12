"""Keeps the research WebSocket recorder running: restarts it after any exit unless the stop file exists.

Desktop-only. It starts research_road90_ws_recorder.py as a child process, logs each start and exit
(exit code only), and backs off when the child fails quickly and repeatedly. Create the stop file
~/.kalshi-research/STOP_RECORDER to end both the recorder and this supervisor cleanly.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
RECORDER = HERE / "research_road90_ws_recorder.py"
KEY_DIR = Path.home() / ".kalshi-research"
STOP = KEY_DIR / "STOP_RECORDER"
LOG = KEY_DIR / "logs" / "supervisor.log"
RUN_SECONDS = 43200  # each child run; the supervisor restarts it after the window
FAST_FAIL_SECONDS = 60
PROGRESS_SECONDS = 300  # no new output for this long while the child runs -> restart it
POLL_SECONDS = 15  # how often the supervisor checks the child and the heartbeat
STOP_GRACE_SECONDS = 120  # after the stop file, wait this long for the recorder to flush and exit before killing
BASE_DELAY_SECONDS = 10  # restart delay after a normal exit or restart
RECORDINGS = KEY_DIR / "recordings"


HEARTBEAT = KEY_DIR / "recorder_heartbeat.json"


_last_good_heartbeat = None  # last successfully parsed heartbeat value (survives transient read errors)


def newest_output_mtime(since: float) -> float:
    """Time of the last MARKET message the recorder reported (not periodic log records).
    A transient read error (for example, a read during a rewrite) keeps the last good value instead of
    counting as silence. Falls back to `since` only until the first good heartbeat exists."""
    global _last_good_heartbeat
    try:
        _last_good_heartbeat = float(__import__("json").loads(HEARTBEAT.read_text(encoding="utf-8"))["last_market_message"])
    except (OSError, ValueError, KeyError):
        pass
    if _last_good_heartbeat is None:
        return since
    return max(_last_good_heartbeat, since)


def log(line: str) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(time.strftime("%Y-%m-%dT%H:%M:%S ") + line + "\n")


LOCK = KEY_DIR / "supervisor.lock"


def _pid_alive(pid: int) -> bool:
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
    return str(pid) in out


def acquire_lock() -> bool:
    """One supervisor at a time. A lock whose owner is gone is treated as stale and replaced."""
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    if LOCK.exists():
        try:
            owner = int(LOCK.read_text(encoding="utf-8").strip())
        except ValueError:
            owner = 0
        if owner and owner != os.getpid() and _pid_alive(owner):
            return False
    LOCK.write_text(str(os.getpid()), encoding="utf-8")
    return True


def release_lock() -> None:
    try:
        if LOCK.exists() and LOCK.read_text(encoding="utf-8").strip() == str(os.getpid()):
            LOCK.unlink()
    except OSError:
        pass


def main() -> None:
    if not acquire_lock():
        log("another supervisor is running; exiting")
        return
    try:
        _run()
    finally:
        release_lock()


def _run() -> None:
    fast_failures = 0
    while not STOP.exists():
        started = time.time()
        log("start recorder")
        child = subprocess.Popen([sys.executable, "-u", str(RECORDER), "--record", "--seconds", str(RUN_SECONDS)],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        code = None
        while code is None:
            try:
                code = child.wait(timeout=POLL_SECONDS)
            except subprocess.TimeoutExpired:
                if STOP.exists():
                    # Graceful stop: the recorder sees the stop file itself, writes its final records and
                    # closes (atomic finalisation). Kill only if it has not exited within the grace period.
                    log("stop file present; waiting for recorder to flush and exit")
                    try:
                        code = child.wait(timeout=STOP_GRACE_SECONDS)
                    except subprocess.TimeoutExpired:
                        log(f"recorder did not exit within {STOP_GRACE_SECONDS}s; killing")
                        child.kill()
                        code = child.wait()
                elif time.time() - newest_output_mtime(started) > PROGRESS_SECONDS:
                    log(f"no output for {PROGRESS_SECONDS}s; restarting recorder")
                    child.kill()
                    code = child.wait()
                    fast_failures = 0
        ran = time.time() - started
        log(f"recorder exited code={code} after {int(ran)}s")
        if STOP.exists():
            break
        fast_failures = fast_failures + 1 if ran < FAST_FAIL_SECONDS else 0
        delay = min(300, BASE_DELAY_SECONDS * (2 ** min(fast_failures, 5))) if fast_failures else BASE_DELAY_SECONDS
        time.sleep(delay)
    log("stop file present; supervisor exiting")


if __name__ == "__main__":
    main()
