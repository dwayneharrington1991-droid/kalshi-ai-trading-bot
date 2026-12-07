"""Create a private, checksum-pinned BIDSHADOW-2 SQLite snapshot after maturity."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from time import monotonic

from research_bidshadow2_evaluate import sha
from research_sledgehammer_cohort import pinned_json, utc_now
from scripts import scalp_bidshadow_study as adapter, scalp_bidshadow_v2 as recorder


def capture(source, destination, registration, digest, *, now=utc_now):
    spec = pinned_json(registration, digest)
    start, end = (adapter._epoch(spec[key]) for key in ("start", "end"))
    if (spec["schema"] != "bidshadow2-study.v1" or spec["mode"] != "shadow_only"
            or not adapter._epoch(spec["registered_at"]) < start < end):
        raise ValueError("invalid BIDSHADOW-2 registration")
    if now() < end:
        raise ValueError("registered study is still sealed")
    if (source.name != f"bidshadow2-{digest}.sqlite3" or source.is_symlink() or not source.is_file()
            or source.stat().st_size > recorder.MAX_LEDGER_BYTES):
        raise ValueError("expected a bounded registered ledger")
    if any(Path(str(source) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
        raise ValueError("registered ledger has active or recovery sidecars")
    if (destination.parent.is_symlink() or not destination.parent.is_dir()
            or destination.parent.stat().st_mode & 0o077 or destination.parent.stat().st_uid != os.getuid()):
        raise ValueError("snapshot requires an existing worker-owned private directory")
    if destination.exists() or destination.is_symlink():
        raise ValueError("snapshot destination already exists")

    deadline = monotonic() + 5.0

    def progress(_status, _remaining, _total):
        if monotonic() >= deadline:
            raise TimeoutError("ledger backup exceeded five seconds")

    with tempfile.TemporaryDirectory(prefix=".bidshadow-snapshot-", dir=destination.parent) as temp:
        staging = Path(temp) / "snapshot.sqlite3"
        with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True, timeout=.25)) as original:
            original.execute("PRAGMA query_only=ON")
            if original.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
                raise ValueError("unexpected registered ledger journal mode")
            with closing(sqlite3.connect(staging)) as copied:
                original.backup(copied, pages=32, progress=progress, sleep=.025)
                if copied.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
                    raise ValueError("snapshot failed SQLite integrity check")
                rows = copied.execute("SELECT value FROM bidshadow_meta WHERE key='artifact_sha256'").fetchone()
                if rows != (spec["artifact_sha256"],):
                    raise ValueError("snapshot artifact differs from registration")
                pending = copied.execute("SELECT COUNT(*) FROM bidshadow_decisions WHERE status='PENDING'").fetchone()[0]
        if staging.stat().st_size > recorder.MAX_LEDGER_BYTES:
            raise ValueError("snapshot exceeds registered size limit")
        checksum = sha(staging)
        staging.chmod(0o400)
        with staging.open("rb") as stream:
            os.fsync(stream.fileno())
        os.link(staging, destination)  # atomic no-clobber publication on the same volume
        directory = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    return {"status": "SNAPSHOT_WRITTEN", "registration_sha256": digest, "snapshot_sha256": checksum,
            "pending": pending, "pending_finalized": pending == 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("source", "destination", "registration"):
        parser.add_argument(f"--{key}", type=Path, required=True)
    parser.add_argument("--registration-sha256", required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(capture(args.source, args.destination, args.registration, args.registration_sha256)))
    except (KeyError, OSError, ValueError, TypeError, sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
