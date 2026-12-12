"""Read-only diagnosis of recordings (DEVELOPMENT ONLY). Opens each file 'rb'; never writes, moves or repairs.

For each file: size, mtime, whether gzip decompresses to the end (or where it breaks), number of complete JSON lines,
the last complete record's received_at, and whether the file was still growing (mtime within ACTIVE_S of now).
Classification: READABLE_COMPLETE, TRUNCATED_GZIP (decompression fails before EOF), PLAIN_PARTIAL_LINE (last line is
incomplete), ACTIVE (mtime recent: may still be written by the recorder).
"""
from __future__ import annotations

import gzip
import json
import os
import time

ACTIVE_S = 300.0


def diagnose(path: str, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    st = os.stat(path)
    out = {"file": os.path.basename(path), "bytes": st.st_size,
           "mtime_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(st.st_mtime)),
           "active": (now - st.st_mtime) < ACTIVE_S}
    gz = path.endswith(".gz")
    records = 0
    last_received = None
    partial_tail = False
    error = None
    try:
        opener = gzip.open if gz else open
        with opener(path, "rb") as fh:
            buf = b""
            while True:
                chunk = fh.read(1 << 20)
                if not chunk:
                    break
                buf += chunk
                lines = buf.split(b"\n")
                buf = lines.pop()
                for ln in lines:
                    if not ln.strip():
                        continue
                    try:
                        rec = json.loads(ln)
                    except ValueError:
                        continue
                    records += 1
                    last_received = rec.get("received_at", last_received)
            if buf.strip():
                partial_tail = True
    except (EOFError, gzip.BadGzipFile, OSError) as exc:
        error = f"{type(exc).__name__}: {exc}"[:160]
    out.update({"complete_records": records, "last_received_at": last_received,
                "partial_tail": partial_tail, "read_error": error})
    if error and "EOF" in error:
        out["class"] = "TRUNCATED_GZIP"
    elif error:
        out["class"] = "UNREADABLE"
    elif partial_tail:
        out["class"] = "PLAIN_PARTIAL_LINE"
    else:
        out["class"] = "READABLE_COMPLETE"
    if out["active"]:
        out["class"] = "ACTIVE_" + out["class"]
    return out


def diagnose_dir(folder: str) -> list:
    names = sorted(n for n in os.listdir(folder) if n.startswith("ws_") and (n.endswith(".jsonl") or n.endswith(".jsonl.gz")))
    return [diagnose(os.path.join(folder, n)) for n in names]
