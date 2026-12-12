"""Fault-injection tests for atomic finalisation and salvage. All files are synthetic temporary files."""
import gzip
import hashlib
import json
import os
import pytest
import research_road90_atomic_finalize as F


def _recs(n):
    return [{"received_at": float(i), "type": "ok", "i": i} for i in range(n)]


def test_clean_close_renames_partial_to_final(tmp_path):
    final = tmp_path / "ws_1.jsonl.gz"
    with F.AtomicGzipWriter(final) as w:
        for r in _recs(5):
            w.write_record(r)
    assert final.exists() and not (tmp_path / "ws_1.jsonl.gz.partial").exists()
    rows = [json.loads(l) for l in gzip.decompress(final.read_bytes()).decode().splitlines()]
    assert [r["i"] for r in rows] == [0, 1, 2, 3, 4]


def test_exception_leaves_partial_and_no_final(tmp_path):
    final = tmp_path / "ws_2.jsonl.gz"
    with pytest.raises(RuntimeError):
        with F.AtomicGzipWriter(final) as w:
            w.write_record({"received_at": 1.0, "type": "ok"})
            raise RuntimeError("simulated crash")
    assert not final.exists()
    assert (tmp_path / "ws_2.jsonl.gz.partial").exists()


def test_fsync_is_called_before_rename(tmp_path, monkeypatch):
    calls = []
    real = os.fsync
    monkeypatch.setattr(F.os, "fsync", lambda fd: (calls.append("fsync"), real(fd)))
    real_replace = os.replace
    monkeypatch.setattr(F.os, "replace", lambda a, b: (calls.append("replace"), real_replace(a, b)))
    with F.AtomicGzipWriter(tmp_path / "ws_3.jsonl.gz") as w:
        w.write_record({"received_at": 1.0})
    assert calls == ["fsync", "replace"]


def test_close_is_idempotent(tmp_path):
    w = F.AtomicGzipWriter(tmp_path / "ws_4.jsonl.gz")
    w.write_record({"received_at": 1.0})
    w.close()
    w.close()
    assert (tmp_path / "ws_4.jsonl.gz").exists()


def test_salvage_recovers_complete_records_from_a_truncated_stream(tmp_path):
    src = tmp_path / "ws_5.jsonl.gz"
    data = "".join(json.dumps(r) + "\n" for r in _recs(400)).encode()
    raw = gzip.compress(data)
    src.write_bytes(raw[: int(len(raw) * 0.8)])
    before = hashlib.sha256(src.read_bytes()).hexdigest()
    out = F.salvage_partial(src, tmp_path / "ws_5.salvaged.jsonl.gz")
    assert 0 < out["records"] < 400
    assert hashlib.sha256(src.read_bytes()).hexdigest() == before


def test_salvage_refuses_to_overwrite(tmp_path):
    src = tmp_path / "ws_6.jsonl.gz"
    with F.AtomicGzipWriter(src) as w:
        w.write_record({"received_at": 1.0})
    dest = tmp_path / "ws_6.salvaged.jsonl.gz"
    F.salvage_partial(src, dest)
    with pytest.raises(FileExistsError):
        F.salvage_partial(src, dest)
