"""Continuous shadow inference (R90-123). DEVELOPMENT ONLY. Writes a LOCAL shadow log. Never places orders, never alerts.

run_shadow(ticks, engine_fns, log_path): for each tick, call each research engine function and append one JSON line
to log_path (a local research file). It has no network, order or alert code path. A delivery transport can be passed
ONLY as the optional `notify` argument, and by default it is None. Tests assert no order or alert module is imported.
Outputs are labelled shadow/research and carry the model digest when present.
"""
from __future__ import annotations

import json
import os
from pathlib import Path


def run_shadow(ticks, engine_fns: dict, log_path: Path, notify=None, max_ticks: int = 10_000) -> dict:
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with open(log_path, "a", encoding="utf-8") as fh:
        for i, tick in enumerate(ticks):
            if i >= max_ticks:
                break
            for name, fn in engine_fns.items():
                rec = {"mode": "SHADOW_RESEARCH", "engine": name, "tick_t": tick.get("t"), "output": fn(tick)}
                fh.write(json.dumps(rec, sort_keys=True, default=str) + "\n")
                written += 1
            fh.flush()
            os.fsync(fh.fileno())
            if notify is not None:  # optional research delivery hook; None by default
                notify(tick)
    return {"status": "shadow_written", "records": written, "log": str(log_path), "orders": 0, "alerts": 0}
