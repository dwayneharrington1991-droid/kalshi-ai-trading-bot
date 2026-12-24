"""Automatic training orchestration (R90-188). DEVELOPMENT ONLY. Research only, no orders, no alerts.

run_once(eligible_fn, load_rows_fn, fit_fn, out_dir): one orchestration pass, meant to be called by a scheduler.
  - If eligible_fn() is False, it writes a status record "awaiting_data" and fits NOTHING.
  - If eligible, it loads rows, fits through fit_fn, and writes a registration file named by a unique run ID.
  - It never overwrites an earlier run's files. Every pass writes its own status record.
Scheduling itself is not configured here: no Windows task is created by this module.
"""
from __future__ import annotations

import datetime
import json
import uuid
from pathlib import Path


def _run_id() -> str:
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"train_{stamp}_{uuid.uuid4().hex[:8]}"


def run_once(eligible_fn, load_rows_fn, fit_fn, out_dir: Path) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    run_id = _run_id()
    status_path = out_dir / f"status_{run_id}.json"
    if not eligible_fn():
        status = {"run_id": run_id, "status": "awaiting_data", "fitted": False}
        status_path.write_text(json.dumps(status, indent=1), encoding="utf-8")
        return status
    rows = load_rows_fn()
    result = fit_fn(rows)
    reg_path = out_dir / f"registration_{run_id}.json"
    if reg_path.exists():
        raise FileExistsError(reg_path.name)
    reg_path.write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")
    status = {"run_id": run_id, "status": result.get("status"), "fitted": result.get("status") == "fitted",
              "registration": reg_path.name}
    status_path.write_text(json.dumps(status, indent=1), encoding="utf-8")
    return status
