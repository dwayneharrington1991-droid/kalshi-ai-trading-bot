"""Scheduled training job (R90-189). DEVELOPMENT ONLY. Research only: no orders, no alerts, no production change.

One pass, run by a Windows scheduled task every 10 minutes (pythonw, IgnoreNew, 5-minute limit):
  1. Emergency stop: exits before reading any data.
  2. Single instance: a lock file (pid-checked). A second pass exits at once.
  3. Eligibility: research_road90_eligibility.run() (fails closed without the protected-windows file; never reads
     protected windows). Evaluations are NOT run here (run_evaluations=False).
  4. Hand-off: writes training_eligible.json for the separate training task (research_road90_training_run).
  4b. Training: research_road90_training_orchestrator.run_once. With no eligible data it fits NOTHING.
     With eligible data it needs labelled rows; no such loader exists yet, so the pass reports awaiting_data.
  5. Heartbeat: one JSON line per pass in ~/.kalshi-research/training_heartbeat.jsonl (never overwritten).
"""
from __future__ import annotations

import datetime
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_eligibility as ELIG  # noqa: E402
import research_road90_training_orchestrator as TO  # noqa: E402

HOME = Path.home() / ".kalshi-research"
LOCK = HOME / "training_job.lock"
HEARTBEAT = HOME / "training_heartbeat.jsonl"
OUT_DIR = HOME / "training"
MARKER = HOME / "training_eligible.json"


def _beat(**fields) -> None:
    HEARTBEAT.parent.mkdir(parents=True, exist_ok=True)
    rec = {"utc": datetime.datetime.now(datetime.timezone.utc).isoformat(), "pid": os.getpid(), **fields}
    with open(HEARTBEAT, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, sort_keys=True) + "\n")


def one_pass() -> dict:
    if ELIG.emergency_stopped():
        _beat(event="emergency_stop")
        return {"status": "emergency_stop"}
    try:
        fd = ELIG.acquire_lock(LOCK)
    except Exception as exc:  # another live pass holds the lock
        _beat(event="skipped_duplicate", reason=str(exc)[:120])
        return {"status": "skipped_duplicate"}
    try:
        # cache_path: unchanged recording files are not re-hashed on every pass (bounded CPU, 90189)
        elig = ELIG.run(run_evaluations=False, cache_path=HOME / "training_eligibility_cache.json")
        eligible_files = [r["file"] for r in elig.get("results", []) if r.get("eligible")]
        result = TO.run_once(
            eligible_fn=lambda: bool(eligible_files),
            load_rows_fn=lambda: [],           # no labelled-row loader yet: nothing is fitted
            fit_fn=lambda rows: {"status": "awaiting_data", "reason": "no labelled rows loader", "n_rows": len(rows)},
            out_dir=OUT_DIR,
        )
        # Hand-off to the separate training task (2-hour limit): the marker lists eligible files for it to act on.
        marker = MARKER
        marker.write_text(json.dumps({"eligible_files": eligible_files, "utc": datetime.datetime.now(
            datetime.timezone.utc).isoformat()}, indent=1), encoding="utf-8")
        _beat(event="pass", eligible_files=len(eligible_files), **{k: result[k] for k in ("run_id", "status", "fitted")})
        return {"status": "pass", "training_status": result["status"], "fitted": result["fitted"],
                "run_id": result["run_id"], "eligible_files": len(eligible_files)}
    finally:
        ELIG.release_lock(fd, LOCK)


if __name__ == "__main__":
    print(json.dumps(one_pass(), indent=1))
