"""Write a registered-phase quote bundle from a pinned standalone off-box snapshot."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile

from export_sledgehammer_development import quote_paths, iso
from research_sledgehammer_cohort import MARKET_SECONDS, market_stream, registry, utc_now


def phase_range(plan, phase, now):
    lo, hi = plan.spans[phase]
    if now < hi:
        raise ValueError("registered phase is still sealed")
    if phase != "prospective" and now >= plan.spans["prospective"][0]:
        raise ValueError("development exports must precede the prospective phase")
    return lo, hi


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def export(snapshot, snapshot_sha, plan, phase, out, *, now=utc_now):
    lo, hi = phase_range(plan, phase, now())
    if (hi - lo) // MARKET_SECONDS >= 120:
        raise ValueError("at most 119 market intervals per standalone export")
    if snapshot.is_symlink() or not snapshot.is_file() or any(
        Path(str(snapshot) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")
    ):
        raise ValueError("use a standalone snapshot without SQLite sidecars")
    if digest(snapshot) != snapshot_sha:
        raise ValueError("snapshot checksum mismatch")

    def snapshot_reader(path):
        return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True, timeout=.25))

    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".registered-quotes-") as temporary:
        staging = Path(temporary)
        quotes = staging / "kalshi.jsonl.gz"
        markets, count = quote_paths(snapshot, quotes, lo, hi, source_reader=snapshot_reader, fail_on_catalog_limit=True)
        if not markets or not count:
            raise ValueError("approved snapshot contains no eligible quote observations")
        manifest = {"since": iso(lo), "until_exclusive": iso(hi), "market_count": len(markets),
                    "kalshi_quote_rows": count, "phase": phase, "registry_sha256": plan.digest,
                    "snapshot_sha256": snapshot_sha,
                    "exported_at": datetime.fromtimestamp(now(), timezone.utc).isoformat(),
                    "files": {quotes.name: {"bytes": quotes.stat().st_size, "sha256": digest(quotes)}}}
        manifest_path = staging / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, sort_keys=True) + "\n", encoding="utf-8")
        sha = digest(manifest_path)
        for _ in market_stream(staging, sha, (lo, hi)):
            pass
        phase_range(plan, phase, now())
        if digest(snapshot) != snapshot_sha:
            raise ValueError("snapshot changed during export")
        out.mkdir(mode=0o700)
        quotes.rename(out / quotes.name)
        manifest_path.rename(out / manifest_path.name)
    return {"manifest_sha256": sha, "markets": len(markets), "quote_rows": count}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--registry", type=Path, required=True)
    ap.add_argument("--registry-sha256", required=True)
    ap.add_argument("--phase", choices=("fit", "calibration", "prospective"), required=True)
    ap.add_argument("--snapshot", type=Path, required=True)
    ap.add_argument("--snapshot-sha256", required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    try:
        plan = registry(args.registry, args.registry_sha256)
        report = export(args.snapshot, args.snapshot_sha256, plan, args.phase, args.out)
        print(json.dumps(report, sort_keys=True))
    except (KeyError, OSError, TypeError, ValueError, sqlite3.Error) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
