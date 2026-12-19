"""Atomic finalisation for research recordings (R90-112). DEVELOPMENT ONLY. Standalone; does not touch the live recorder.

AtomicGzipWriter writes to <final>.partial and, only on a clean close(), flushes, closes the gzip stream, fsyncs and
renames to <final> (os.replace, atomic on the same volume). If the process dies or an exception escapes the block,
the final name is never created and the .partial file remains for salvage.
salvage_partial() reads every COMPLETE JSON line from a .partial or truncated .gz file (tolerant reader) and writes
them to a new file; it never modifies the source.
"""
from __future__ import annotations

import gzip
import json
import os
import zlib
from pathlib import Path


class AtomicGzipWriter:
    def __init__(self, final_path: Path):
        self.final = Path(final_path)
        self.partial = self.final.with_name(self.final.name + ".partial")
        self._raw = open(self.partial, "wb")
        self._gz = gzip.GzipFile(fileobj=self._raw, mode="wb")
        self._closed = False

    def write_record(self, obj: dict) -> None:
        self._gz.write((json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8"))

    def flush(self) -> None:
        self._gz.flush()
        self._raw.flush()

    def close(self) -> Path:
        if self._closed:
            return self.final
        self._gz.close()
        self._raw.flush()
        os.fsync(self._raw.fileno())
        self._raw.close()
        os.replace(self.partial, self.final)
        self._closed = True
        return self.final

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.close()
        else:
            # Do not finalise on error: leave the .partial for salvage, close handles without renaming.
            try:
                self._gz.close()
            except Exception:
                pass
            self._raw.close()
            self._closed = True
        return False


def _iter_complete_lines(path: Path):
    raw = path.read_bytes()
    if raw[:2] == b"\x1f\x8b":
        try:
            text = gzip.decompress(raw).decode("utf-8", "replace")
        except (OSError, EOFError, zlib.error):
            text = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(raw).decode("utf-8", "replace")
    else:
        text = raw.decode("utf-8", "replace")
    parts = text.split("\n")
    for line in parts[:-1]:  # the last element is an incomplete line
        if line.strip():
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def salvage_partial(source: Path, dest: Path) -> dict:
    """Copy every complete record from source into a NEW finalised gzip at dest. Source is never modified."""
    source, dest = Path(source), Path(dest)
    if dest.exists():
        raise FileExistsError(f"refusing to overwrite {dest}")
    n = 0
    with AtomicGzipWriter(dest) as w:
        for rec in _iter_complete_lines(source):
            w.write_record(rec)
            n += 1
    return {"records": n, "dest": str(dest)}
