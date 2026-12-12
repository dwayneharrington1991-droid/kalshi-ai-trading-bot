"""Supervision loop for research_road90_eligibility (DEVELOPMENT ONLY). Check-only; runs no evaluations.

Each iteration: stop if the emergency stop file exists; take the single-instance lock; run the check; append one
JSON line to the supervisor log; release the lock; sleep. Launching this as a persistent process or a scheduled
task is an owner decision and is NOT done by this file. --max-iterations bounds a run (used by tests).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_eligibility as E  # noqa: E402

LOG = Path.home() / ".kalshi-research" / "eligibility_supervisor.log"


def supervise(max_iterations: int, interval_s: float, log_path: Path = LOG, sleep=time.sleep) -> dict:
    done = 0
    stopped = None
    for i in range(max_iterations):
        if E.emergency_stopped():
            stopped = "emergency stop file present"
            break
        try:
            fd = E.acquire_lock()
        except E.Stopped as e:
            stopped = str(e)
            break
        t0 = time.time()
        try:
            res = E.run(run_evaluations=False)
            entry = {"checked_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0)), "duration_s": round(time.time() - t0, 1), "pid": __import__("os").getpid(), "iteration": i, "new_files": res["new_files"],
                     "eligible": sum(1 for r in res["results"] if r["eligible"]),
                     "protected_file_present": res["protected_file_present"]}
        finally:
            E.release_lock(fd)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
        done += 1
        if i < max_iterations - 1:
            sleep(interval_s)
    return {"iterations_completed": done, "stopped": stopped}


HEARTBEAT = Path.home() / ".kalshi-research" / "supervisor_heartbeat.jsonl"
CRASH = Path.home() / ".kalshi-research" / "supervisor_crash.log"


def _beat(event: str, **extra) -> None:
    """Every start, end and interruption writes one line, so a silent death is visible next time."""
    import os
    HEARTBEAT.parent.mkdir(parents=True, exist_ok=True)
    rec = {"event": event, "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "pid": os.getpid(), **extra}
    with HEARTBEAT.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")


if __name__ == "__main__":
    import traceback
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-iterations", type=int, default=1)
    ap.add_argument("--interval-s", type=float, default=600.0)
    a = ap.parse_args()
    _beat("start", max_iterations=a.max_iterations)
    try:
        out = supervise(a.max_iterations, a.interval_s)
        _beat("end", **out)
        print(json.dumps(out))
    except KeyboardInterrupt:
        # A console interrupt (Windows exit code 0xC000013A) lands here instead of killing the process silently.
        CRASH.parent.mkdir(parents=True, exist_ok=True)
        with CRASH.open("a", encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) + " KeyboardInterrupt\n" + traceback.format_exc())
        _beat("interrupted")
        sys.exit(3)
    except BaseException as e:
        CRASH.parent.mkdir(parents=True, exist_ok=True)
        with CRASH.open("a", encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) + " " + type(e).__name__ + "\n" + traceback.format_exc())
        _beat("failed", error=type(e).__name__)
        raise
