"""Keeps the research WebSocket recorder running: restarts it after any exit unless the stop file exists.

Desktop-only. It starts research_road90_ws_recorder.py as a child process, logs each start and exit
(exit code only), and backs off when the child fails quickly and repeatedly. Create the stop file
~/.kalshi-research/STOP_RECORDER to end both the recorder and this supervisor cleanly.
"""
from __future__ import annotations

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


def log(line: str) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(time.strftime("%Y-%m-%dT%H:%M:%S ") + line + "\n")


def main() -> None:
    fast_failures = 0
    while not STOP.exists():
        started = time.time()
        log("start recorder")
        child = subprocess.Popen([sys.executable, "-u", str(RECORDER), "--record", "--seconds", str(RUN_SECONDS)],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        code = child.wait()
        ran = time.time() - started
        log(f"recorder exited code={code} after {int(ran)}s")
        if STOP.exists():
            break
        fast_failures = fast_failures + 1 if ran < FAST_FAIL_SECONDS else 0
        delay = min(300, 10 * (2 ** min(fast_failures, 5))) if fast_failures else 10
        time.sleep(delay)
    log("stop file present; supervisor exiting")


if __name__ == "__main__":
    main()
