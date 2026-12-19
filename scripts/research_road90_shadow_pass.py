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

import re
import datetime
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_book as BK  # noqa: E402
import research_road90_eligibility as ELIG  # noqa: E402
import research_road90_price_dev_run as DR  # noqa: E402
import research_road90_shadow_pipeline as SP  # noqa: E402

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


def _newest_recording() -> Path | None:
    files = [p for p in RECORD_DIR.glob("ws_*.jsonl.gz*")]
    return max(files, key=lambda p: p.stat().st_mtime) if files else None


_TICKER_CLOSE = re.compile(r"^KXBTC15M-26([A-Z]{3})(\d{2})(\d{2})(\d{2})-")
_MONTHS = {m: i for i, m in enumerate(["JAN","FEB","MAR","APR","MAY","JUN","JUL","AUG","SEP","OCT","NOV","DEC"], 1)}


def market_close_epoch(ticker):
    """Close time encoded in a KXBTC15M ticker (Eastern wall clock). None when it cannot be read: fail closed (90276)."""
    m = _TICKER_CLOSE.match(ticker or "")
    if not m or m.group(1) not in _MONTHS:
        return None
    from datetime import datetime
    from zoneinfo import ZoneInfo
    try:
        dt = datetime(2026, _MONTHS[m.group(1)], int(m.group(2)), int(m.group(3)), int(m.group(4)),
                      tzinfo=ZoneInfo("America/New_York"))
    except ValueError:
        return None
    return dt.timestamp()


def _select_ticks(rec: Path):
    """Most recent OPEN market whose history covers 130 s before the decision times (the newest snapshot may be too new).
    A decision time at or after the market's close is never prospective, so such markets are skipped (90276)."""
    last_t = None
    snaps = []                      # (snapshot_time, ticker) in file order
    for r in BK.iter_records(rec):
        last_t = float(r.get("received_at", 0.0))
        if r.get("type") == "orderbook_snapshot":
            snaps.append((last_t, r["msg"].get("market_ticker")))
    if last_t is None or not snaps:
        return None, []
    for snap_t, ticker in reversed(snaps):
        ticks = [last_t - s for s in (5.0, 15.0, 25.0)]
        ticks = [t for t in ticks if t >= snap_t + 130.0]
        close = market_close_epoch(ticker)
        if close is None:
            continue                               # cannot prove the market is open: skip (fail closed)
        ticks = [t for t in ticks if t < close]
        if ticks:
            return ticker, ticks
    return snaps[-1][1], []


def _load_forecasters(_names=FORECASTERS) -> tuple:
    loaded, failed = {}, {}
    for name in _names:
        try:
            fn, _ = DR.load_forecaster(name)
            loaded[name] = fn
        except BaseException as exc:  # noqa: BLE001 - a failed model is reported, never fatal to the pass
            failed[name] = f"{type(exc).__name__}: {str(exc)[:160]}"
    return loaded, failed


def one_pass(recording_dir: Path = RECORD_DIR, out_dir: Path = SHADOW_DIR, lock: Path = LOCK,
             forecasters_fn=_load_forecasters) -> dict:
    if ELIG.emergency_stopped():
        _beat(event="emergency_stop")
        return {"status": "emergency_stop"}
    try:
        fd = ELIG.acquire_lock(lock)
    except Exception as exc:
        _beat(event="skipped_duplicate", reason=str(exc)[:120])
        return {"status": "skipped_duplicate"}
    try:
        rec = _newest_recording()
        if rec is None:
            _beat(event="no_recording")
            return {"status": "no_recording"}
        ticker, ticks = _select_ticks(rec)
        if not ticks:
            _beat(event="no_decision_time", recording=rec.name, ticker=ticker)
            return {"status": "no_decision_time", "recording": rec.name}
        loaded, failed = forecasters_fn()
        run_id = DR.new_run_id("shadow")
        manifest = SP.run_pipeline([rec], ticker, [{"t": t} for t in ticks], loaded,
                                   run_id=run_id, out_dir=out_dir, length=128)
        manifest.update({"recording": rec.name, "load_failed": failed})
        _beat(event="pass", run_id=run_id, recording=rec.name, ticker=ticker, ticks=len(ticks),
              forecasters_loaded=sorted(loaded), load_failed=failed)
        return {"status": "pass", "run_id": run_id, "manifest": manifest}
    finally:
        ELIG.release_lock(fd, lock)


if __name__ == "__main__":
    print(json.dumps(one_pass(), indent=1, default=str)[:2000])
