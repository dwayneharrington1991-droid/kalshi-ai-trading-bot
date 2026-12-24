"""Persistent continuous shadow scanning: one scheduled pass (R90-192). DEVELOPMENT ONLY. Research only.

Each pass (run by Windows task Road90ShadowScan in the forecast environment):
  1. Emergency stop check, then a single-instance lock (a second pass exits at once).
  2. Newest recording file (live file included: causal replay reads only messages received before each decision).
  3. Most recent market with a book snapshot; decision times only where 130 s of that market's history exist.
  4. Each forecaster is loaded in its own try block: a failed load is reported as load_failed, others still run.
  5. One combined run under a unique run ID (research_road90_shadow_pipeline), logs never overwritten.
  6. Heartbeat line per pass in ~/.kalshi-research/shadow_heartbeat.jsonl.
No orders, no alerts, no Telegram. Outputs are research records only.
"""
from __future__ import annotations

from contextlib import redirect_stdout
import datetime
import json
import os
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_book as BK  # noqa: E402
import research_road90_eligibility as ELIG  # noqa: E402
import research_road90_price_dev_run as DR  # noqa: E402
import research_road90_shadow_pipeline as SP  # noqa: E402
from research_road90_worker_budget import set_memory_limit, worker_slot  # noqa: E402

HOME = Path.home() / ".kalshi-research"
RECORD_DIR = HOME / "recordings"
SHADOW_DIR = HOME / "shadow"
LOCK = HOME / "shadow_scan.lock"
HEARTBEAT = HOME / "shadow_heartbeat.jsonl"
FORECASTERS = ("tirex", "timesfm", "chronos2", "chronos_bolt")


def _beat(**fields) -> None:
    HEARTBEAT.parent.mkdir(parents=True, exist_ok=True)
    rec = {"utc": datetime.datetime.now(datetime.timezone.utc).isoformat(), "pid": os.getpid(), **fields}
    with open(HEARTBEAT, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, sort_keys=True, default=str) + "\n")


def _newest_recording(folder) -> Path | None:
    return max(folder.glob("ws_*.jsonl.gz*"), key=lambda p: p.stat().st_mtime, default=None)


def _select_ticks(rec: Path):
    """Most recent market whose history covers 130 s before the decision times (the newest snapshot may be too new)."""
    last_t, newest = None, None
    for r in BK.iter_records(rec):
        last_t = float(r.get("received_at", 0.0))
        if r.get("type") == "orderbook_snapshot":
            newest = r["msg"].get("market_ticker")
    if last_t is None or newest is None:
        return None, []
    ticks = [last_t - s for s in (5.0, 15.0, 25.0)]
    chosen, usable = newest, []
    for r in BK.iter_records(rec):
        if r.get("type") == "orderbook_snapshot" and r["received_at"] <= ticks[0] - 130:
            chosen = r["msg"].get("market_ticker")
            usable = [t for t in ticks if t >= r["received_at"] + 130]
    return chosen, usable


def _load_forecasters(_names=FORECASTERS) -> tuple:
    loaded, failed = {}, {}
    for name in _names:
        try:
            fn, _ = DR.load_forecaster(name)
            loaded[name] = fn
        except BaseException as exc:  # noqa: BLE001 - a failed model is reported, never fatal to the pass
            failed[name] = f"{type(exc).__name__}: {str(exc)[:160]}"
    return loaded, failed


def isolated_forecasters(contexts, fd):
    """Load at most one heavyweight price model per child lifetime."""
    executable = Path(sys.executable)
    if executable.name.lower() == "pythonw.exe":
        executable = executable.with_name("python.exe")
    env = dict(os.environ, OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
    # On Linux a child retains the OS slot if its supervisor is killed.
    inherited = {"pass_fds": (fd,)} if os.name != "nt" else {}
    loaded, failed = {}, {}
    for name in FORECASTERS:
        try:
            completed = subprocess.run([str(executable), __file__, "--forecast-worker", name],
                                       input=json.dumps(contexts), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                       text=True, timeout=120, env=env, check=True, **inherited)
            outputs = json.loads(completed.stdout)
            if not isinstance(outputs, list) or len(outputs) != len(contexts):
                raise ValueError("forecast worker returned incomplete batch")
            results = dict(zip(map(tuple, contexts), outputs, strict=True))
            loaded[name] = lambda values, _, records=results: records[tuple(values)]
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            failed[name] = type(exc).__name__
    return loaded, failed


def one_pass(recording_dir: Path | None = None, out_dir: Path = SHADOW_DIR, lock: Path = LOCK,
             forecasters_fn=isolated_forecasters) -> dict:
    if ELIG.emergency_stopped():
        _beat(event="emergency_stop")
        return {"status": "emergency_stop"}
    try:
        fd = ELIG.acquire_lock(lock)
    except Exception as exc:
        _beat(event="skipped_duplicate", reason=str(exc)[:120])
        return {"status": "skipped_duplicate"}
    try:
        with worker_slot(lock.parent / "heavy-research.lock") as acquired:
            if not acquired:
                _beat(event="skipped_duplicate", reason="shared research worker slot occupied")
                return {"status": "skipped_duplicate"}
            return _pass(recording_dir or RECORD_DIR, out_dir, forecasters_fn, acquired)
    finally:
        ELIG.release_lock(fd, lock)


def _pass(recording_dir, out_dir, forecasters_fn, fd):
    rec = _newest_recording(recording_dir)
    if rec is None:
        _beat(event="no_recording")
        return {"status": "no_recording"}
    ticker, ticks = _select_ticks(rec)
    if not ticks:
        _beat(event="no_decision_time", recording=rec.name, ticker=ticker)
        return {"status": "no_decision_time", "recording": rec.name}
    run_id = DR.new_run_id("shadow")
    snapshots = {t: SP.INR.snapshot([rec], ticker, t, grid_length=128) for t in ticks}
    if forecasters_fn is isolated_forecasters:
        contexts = [SP.PS.mid_context(snapshots[t][0], t, 128)[0] for t in ticks]
        loaded, failed = isolated_forecasters(contexts, fd)
    else:
        loaded, failed = forecasters_fn()
    manifest = SP.run_pipeline([rec], ticker, [{"t": t} for t in ticks], loaded,
                               run_id=run_id, out_dir=out_dir, length=128,
                               snapshot_fn=lambda _paths, _ticker, t: snapshots[t])
    manifest.update({"recording": rec.name, "load_failed": failed})
    _beat(event="pass", run_id=run_id, recording=rec.name, ticker=ticker, ticks=len(ticks),
          forecasters_loaded=sorted(loaded), load_failed=failed)
    return {"status": "pass", "run_id": run_id, "manifest": manifest}

if __name__ == "__main__":
    if sys.argv[1:2] == ["--forecast-worker"] and len(sys.argv) == 3 and sys.argv[2] in FORECASTERS:
        if os.name != "nt":
            set_memory_limit(os.environ.get("ROAD90_SHADOW_MEMORY_MIB", "3072"))
        contexts = json.loads(sys.stdin.read(16384))
        if not 0 < len(contexts) <= 3 or any(len(values) > 128 for values in contexts):
            raise ValueError("forecast worker context budget exceeded")
        with redirect_stdout(sys.stderr):
            fn, _ = DR.load_forecaster(sys.argv[2])
            forecast = [fn(values, 60) for values in contexts]
        print(json.dumps(forecast))
    else:
        set_memory_limit(os.environ.get("ROAD90_SHADOW_MEMORY_MIB", "3072"))
        print(json.dumps(one_pass(), indent=1, default=str)[:2000])
