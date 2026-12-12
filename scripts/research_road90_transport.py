"""Research transport adapter. DRY-RUN IS THE DEFAULT AND THE ONLY MODE THAT EXISTS HERE.

- dry_run (default): appends the record as one JSON line to a local outbox file. No network, no credentials read.
- live: refused with NotConfigured. No owner-approved research channel exists in this repository (see the queue item
  "Research Telegram delivery (desktop-only)", BLOCKED on an owner decision). This module never imports an HTTP client
  and never reads the production alerts credentials file.
A record must carry research_only=true, alert=false, order=false; anything else is refused before any write.
"""
from __future__ import annotations

import json
from pathlib import Path

REQUIRED = {"research_only": True, "alert": False, "order": False}


class NotConfigured(RuntimeError):
    pass


class RefusedRecord(ValueError):
    pass


class Transport:
    def __init__(self, mode: str = "dry_run", outbox: Path | None = None):
        if mode not in ("dry_run", "live"):
            raise ValueError("mode must be dry_run or live")
        self.mode = mode
        self.outbox = outbox

    def _check(self, record: dict) -> None:
        for k, v in REQUIRED.items():
            if record.get(k) is not v:
                raise RefusedRecord(f"record must have {k}={v!r}")

    def send(self, record: dict) -> str:
        self._check(record)
        if self.mode == "live":
            raise NotConfigured("no owner-approved research channel is configured; live send is refused")
        if self.outbox is None:
            raise ValueError("dry_run needs an outbox path")
        self.outbox.parent.mkdir(parents=True, exist_ok=True)
        with open(self.outbox, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, sort_keys=True) + "\n")
        return "dry_run_written"
