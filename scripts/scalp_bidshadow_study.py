"""Opt-in BIDSHADOW-2 adapter for an independently registered shadow study."""
import hashlib
import json
from datetime import datetime
from pathlib import Path

from scripts import scalp_bidshadow as v1, scalp_bidshadow_v2 as v2

# Independent from the completed/frozen studies, including authoritative r3.
EARLIEST_OPEN = datetime.fromisoformat("2026-12-11T14:00:00+00:00").timestamp()


def _epoch(value):
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("explicit study timezone required")
    return parsed.timestamp()


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class RegisteredBidShadow:
    def __init__(self, plan_path, plan_sha256, artifact, private_directory):
        plan_path = Path(plan_path)
        if _sha(plan_path) != plan_sha256:
            raise ValueError("BIDSHADOW-2 study digest mismatch")
        spec = json.loads(plan_path.read_bytes())
        if spec["schema"] != "bidshadow2-study.v1" or spec["mode"] != "shadow_only":
            raise ValueError("invalid BIDSHADOW-2 registration")
        self.start, self.end = (_epoch(spec[k]) for k in ("start", "end"))
        if (not _epoch(spec["registered_at"]) < self.start < self.end or self.start < EARLIEST_OPEN
                or self.start % 900 or self.end % 900):
            raise ValueError("invalid BIDSHADOW-2 clock")
        excluded = spec["protected_windows"]
        if not excluded:
            raise ValueError("protected-window inventory is required")
        for window in excluded.values():
            lo, hi = map(_epoch, window)
            if not lo < hi or self.start < hi and lo < self.end:
                raise ValueError("BIDSHADOW-2 overlaps a protected window")
        files = {"adapter": __file__, "recorder": v2.__file__, "bid_logic": v1.__file__}
        if spec["code_sha256"] != {key: _sha(path) for key, path in files.items()}:
            raise ValueError("BIDSHADOW-2 registered code differs")
        directory = Path(private_directory)
        if not directory.is_dir() or directory.is_symlink() or directory.stat().st_mode & 0o077:
            raise ValueError("BIDSHADOW-2 needs a private state directory")
        self.ledger = directory / f"bidshadow2-{plan_sha256}.sqlite3"
        self.artifact = Path(artifact)
        self.artifact_sha = spec["artifact_sha256"]
        if v1.load(self.artifact, self.artifact_sha) is None:
            raise ValueError("BIDSHADOW-2 artifact failed validation")
        self.recorder = None
        self.finished = False

    def step(self, ts, market, row, fresh):
        if v1._num(ts, self.start) is None or self.finished:
            return
        if ts >= self.end and not self.ledger.is_file():
            self.finished = True
            return
        if self.recorder is None:
            self.recorder = v2.DurableBidShadow(self.artifact, self.ledger, self.artifact_sha)
        if ts >= self.end:
            with self.recorder.lock:
                for decision in list(self.recorder.pending):
                    status = "MISSED_ENTRY" if decision["entry"] is None else "UNOBSERVED"
                    self.recorder._close(decision, status)
            self.finished = True
        elif market is not None and self.start <= market["opens"] and market["opens"] + 900 <= self.end:
            self.recorder.step(ts, market, row, fresh)
