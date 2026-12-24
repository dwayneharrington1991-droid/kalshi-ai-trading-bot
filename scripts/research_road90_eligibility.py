"""Eligibility check for NEW recorded data, and approved-evaluation runner (DEVELOPMENT ONLY).

Rule (a recording is ELIGIBLE only if all hold):
  1. venue timing present: at least one record whose msg carries a venue `clock` or `ts` field
  2. no gap over MAX_GAP_S between consecutive received_at values
  3. does not overlap any protected window; protected windows come from a required JSON file.
     If that file is absent, NO file is eligible (fail closed).
Already-evaluated files are tracked in a state file, so only NEW files are considered.
Evaluations run ONLY if registered in APPROVED_EVALUATIONS in this module. The production registry is EMPTY, so the
default run checks eligibility and executes nothing.
Safety: single-instance lock (exclusive lock file, no fcntl so it works on Windows) and the emergency stop
.claude/ROAD90_STOP, which makes the script exit before reading any data.
"""
from __future__ import annotations

import gzip
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EMERGENCY_STOP = ROOT / ".claude" / "ROAD90_STOP"
RECORDINGS = Path.home() / ".kalshi-research" / "recordings"
STATE = Path.home() / ".kalshi-research" / "eligibility_state.json"
LOCK = Path.home() / ".kalshi-research" / "eligibility.lock"
PROTECTED = Path.home() / ".kalshi-research" / "protected_windows.json"
MAX_GAP_S = 60.0

def _integrity_evaluation(path) -> dict:
    """Registered evaluation (R90-111): recording integrity facts. Signature fn(path) matches the runner. Runs only on
    files that pass eligibility. The ticker-based wrappers (book_top_series, reversal_baseline_120) need parameters the
    runner does not supply, so they are NOT registered here."""
    import research_road90_recording_wrappers as W
    return W.integrity(Path(path))


def _reversal_evaluation(path) -> dict:
    """Registered (R90-111 item 4): reversal baseline with official close times from the local metadata cache."""
    import research_road90_recording_wrappers as W
    return W.scheduled_reversal_evaluation(Path(path))


APPROVED_EVALUATIONS: dict = {"integrity": _integrity_evaluation, "reversal_baseline_120": _reversal_evaluation}   # name -> callable(path) -> dict. Runs only on eligible files; the monitor passes run_evaluations=False.


class Stopped(Exception):
    pass


def emergency_stopped() -> bool:
    return EMERGENCY_STOP.exists()


def acquire_lock(path: Path | None = None) -> int:
    path = path or LOCK
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        # Stale lock: its recorded owner is gone (e.g. the process was stopped mid-run). Remove it once and retry.
        if _lock_owner_alive(path):
            raise Stopped(f"another instance holds {path}")
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise Stopped(f"another instance holds {path}")
    os.write(fd, str(os.getpid()).encode())
    return fd


def _lock_owner_alive(path: Path) -> bool:
    """True if the PID recorded in the lock file is a running process. Uses tasklist, never os.kill (on Windows
    os.kill can terminate the target). An unreadable or empty lock counts as NOT alive only if it cannot be read."""
    import subprocess
    try:
        pid = int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return True  # cannot prove stale: keep the lock (fail closed)
    if os.name == "posix":
        # Signal 0 only tests existence; it never terminates the target. ESRCH = no such process.
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True   # exists but owned by another user: alive
        except (OSError, OverflowError, ValueError):
            return True   # cannot check: fail closed
        return True
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"],
                             capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return True  # cannot check: fail closed
    return _is_python_pid_line(out, pid)


def _is_python_pid_line(tasklist_csv: str, pid: int) -> bool:
    """A recorded PID is the lock owner only if that PID is a Python interpreter. A PID reused by an unrelated
    process (for example a service) is stale, so the lock is recoverable (90276)."""
    import csv
    import io
    for row in csv.reader(io.StringIO(tasklist_csv)):
        if len(row) >= 2 and row[1].strip() == str(pid):
            return row[0].lower().startswith("python")
    return False


def release_lock(fd: int, path: Path | None = None) -> None:
    os.close(fd)
    path = path or LOCK
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def _lines(path: Path):
    opener = gzip.open if path.name.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


def check_file(path: Path, protected: list) -> dict:
    try:
        return _check_file(path, protected)
    except (EOFError, OSError, ValueError, gzip.BadGzipFile) as e:
        # truncated, still being written, or not valid JSON lines: never eligible
        return {"file": path.name, "records": 0, "first_received_at": None, "last_received_at": None,
                "max_gap_s": None, "venue_timing": False, "protected_overlaps": [], "eligible": False,
                "reasons": [f"unreadable or truncated ({type(e).__name__}); possibly still being written"]}


def _check_file(path: Path, protected: list) -> dict:
    timing = False
    last = None
    max_gap = 0.0
    first = None
    lastt = None
    n = 0
    for rec in _lines(path):
        n += 1
        t = rec.get("received_at")
        if t is None:
            continue
        if first is None:
            first = t
        lastt = t
        if last is not None:
            max_gap = max(max_gap, t - last)
        last = t
        msg = rec.get("msg")
        if isinstance(msg, dict) and ("clock" in msg or "ts" in msg or "ts_ms" in msg):
            timing = True
    overlaps = []
    if first is not None:
        for start, end in protected:
            if first <= end and lastt >= start:
                overlaps.append([start, end])
    reasons = []
    if not timing:
        reasons.append("no venue timing")
    if max_gap > MAX_GAP_S:
        reasons.append(f"gap {max_gap:.1f}s over {MAX_GAP_S}s")
    if overlaps:
        reasons.append("overlaps protected window")
    return {"file": path.name, "records": n, "first_received_at": first, "last_received_at": lastt,
            "max_gap_s": round(max_gap, 3), "venue_timing": timing, "protected_overlaps": overlaps,
            "eligible": not reasons, "reasons": reasons}


def load_protected(path: Path | None = None):
    path = path or PROTECTED
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    spans = [(float(a), float(b)) for a, b in data]
    # 90300: the owner's standing rule protects Dec 12 00:00 to Dec 17 18:00 as one span. The verified list has an
    # unlisted gap (Dec 14 00:00-04:00), which let a Dec 14 recording be marked eligible. Add the conservative span.
    spans.append((CONSERVATIVE_PROTECTED_START, CONSERVATIVE_PROTECTED_END))
    return spans


CONSERVATIVE_PROTECTED_START = 1797033600.0   # 2026-12-12T00:00:00Z
CONSERVATIVE_PROTECTED_END = 1797530400.0     # 2026-12-17T18:00:00Z (evaluation boundary, exclusive)


CACHE = Path.home() / ".kalshi-research" / "eligibility_check_cache.json"
FINALIZED_AGE_S = 3600.0   # a file untouched for an hour is treated as finalized; active files are always re-read


def _protected_digest(protected) -> str:
    import hashlib
    return hashlib.sha256(json.dumps(protected, sort_keys=True).encode("utf-8")).hexdigest()


def _fingerprint(path: Path, pdig: str) -> dict:
    st = path.stat()
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "protected": pdig}


def _is_finalized(path: Path) -> bool:
    import time as _t
    return (_t.time() - path.stat().st_mtime) >= FINALIZED_AGE_S


def _load_cache(path: Path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")) if Path(path).exists() else {}
    except (OSError, ValueError):
        return {}


def _save_cache(path: Path, cache: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(cache, sort_keys=True), encoding="utf-8")
    import os as _o
    _o.replace(tmp, path)


def run(recordings: Path | None = None, state_path: Path | None = None, protected_path: Path | None = None,
        run_evaluations: bool = False, cache_path: Path | None = None) -> dict:
    if emergency_stopped():
        raise Stopped("emergency stop file present; no data read")
    recordings = recordings or RECORDINGS
    state_path = state_path or STATE
    protected = load_protected(protected_path)
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {"seen": []}
    seen = set(state["seen"])
    results = []
    files = sorted(p for p in recordings.glob("ws_*.jsonl*") if p.is_file()) if recordings.exists() else []
    new = [p for p in files if p.name not in seen]
    if protected is None:
        for p in new:
            results.append({"file": p.name, "eligible": False, "reasons": ["protected windows file absent; fail closed"]})
    else:
        cache = _load_cache(cache_path or CACHE)
        pdig = _protected_digest(protected)
        for p in files:
            try:
                fp = _fingerprint(p, pdig)
            except FileNotFoundError:
                # The recorder renames .partial to .gz on rotation: a file listed a moment ago can be gone now.
                # Not eligible this run; the next run lists it again (90286: this race crashed the scheduler).
                results.append({"file": p.name, "eligible": False, "reasons": ["renamed or removed during scan; re-checked next run"]})
                continue
            cached = cache.get(p.name)
            if cached and cached.get("fp") == fp:
                res = dict(cached["result"])
            else:
                try:
                    res = check_file(p, protected)
                    finalized = _is_finalized(p)
                except FileNotFoundError:
                    results.append({"file": p.name, "eligible": False, "reasons": ["renamed or removed during scan; re-checked next run"]})
                    continue
                if finalized:
                    cache[p.name] = {"fp": fp, "result": res}
                    _save_cache(cache_path or CACHE, cache)  # save per file, so a cut-short run keeps its progress
            if p.name not in seen:
                results.append(res)
        _save_cache(cache_path or CACHE, cache)
    evaluated = []
    if run_evaluations and APPROVED_EVALUATIONS:
        for r in results:
            if r["eligible"]:
                for name, fn in APPROVED_EVALUATIONS.items():
                    evaluated.append({"file": r["file"], "evaluation": name, "result": fn(recordings / r["file"])})
    if run_evaluations:
        # a file counts as evaluated only when evaluations were actually requested for it
        seen.update(r["file"] for r in results)
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps({"seen": sorted(seen)}, indent=1), encoding="utf-8")
    return {"status": "development_only", "new_files": len(new), "results": results,
            "protected_file_present": protected is not None,
            "approved_evaluations_registered": sorted(APPROVED_EVALUATIONS),
            "evaluations_run": evaluated}


if __name__ == "__main__":
    fd = None
    try:
        fd = acquire_lock()
        print(json.dumps(run(), indent=1))
    except Stopped as e:
        print(json.dumps({"stopped": str(e)}))
        sys.exit(0)
    finally:
        if fd is not None:
            release_lock(fd)
