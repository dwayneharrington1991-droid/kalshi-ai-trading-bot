"""Bounded-memory tail reader for the FLIP monitors (90286). Research tests; no network, no production data."""
import gzip
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_road90_flip_monitor as M  # noqa: E402


def _lines(n, start=0):
    return [json.dumps({"type": "x", "i": i, "pad": "p" * 200}) for i in range(start, start + n)]


def test_chunked_read_matches_full_read(tmp_path, monkeypatch):
    path = tmp_path / "ws_1.jsonl.gz"
    payload = "\n".join(_lines(3000)) + "\n"
    path.write_bytes(gzip.compress(payload.encode()))
    monkeypatch.setattr(M, "CHUNK_BYTES", 97)           # many tiny chunks, boundaries inside lines
    streamed = [r["i"] for r in M.Tail(path).iter_new_records()]
    assert streamed == list(range(3000))


def test_multi_member_gzip_is_not_dropped(tmp_path):
    path = tmp_path / "ws_2.jsonl.gz"
    path.write_bytes(gzip.compress(("\n".join(_lines(5)) + "\n").encode())
                     + gzip.compress(("\n".join(_lines(4, 5)) + "\n").encode()))
    assert [r["i"] for r in M.Tail(path).iter_new_records()] == list(range(9))


def test_resume_from_offset_after_append(tmp_path):
    # A live .partial grows by appending a gzip member; the reader keeps its byte offset and reads only new records.
    path = tmp_path / "ws_3.jsonl.gz.partial"
    path.write_bytes(gzip.compress(("\n".join(_lines(10)) + "\n").encode()))
    tail = M.Tail(path)
    assert [r["i"] for r in tail.iter_new_records()] == list(range(10))
    with open(path, "ab") as fh:
        fh.write(gzip.compress(("\n".join(_lines(5, 10)) + "\n").encode()))
    assert [r["i"] for r in tail.iter_new_records()] == list(range(10, 15))
    assert list(tail.iter_new_records()) == []


def test_capped_steps_resume_exactly_where_they_stopped(tmp_path, monkeypatch):
    path = tmp_path / "ws_5.jsonl.gz.partial"
    path.write_bytes(gzip.compress(("\n".join(_lines(4000)) + "\n").encode()))
    monkeypatch.setattr(M, "CHUNK_BYTES", 64)
    tail = M.Tail(path)
    got, calls = [], 0
    while True:
        got += [r["i"] for r in tail.iter_new_records(max_bytes=200)]
        calls += 1
        if not tail.more:
            break
    assert got == list(range(4000))
    assert calls > 1                                    # the cap really split the backlog


def test_discard_skips_backlog_without_yielding(tmp_path):
    path = tmp_path / "ws_4.jsonl.gz"
    path.write_bytes(gzip.compress(("\n".join(_lines(50)) + "\n").encode()))
    tail = M.Tail(path)
    assert list(tail.iter_new_records(discard=True)) == []
    assert list(tail.iter_new_records()) == []          # nothing new after the backlog was discarded


def test_rss_is_a_positive_number():
    value = M.rss_mb()
    assert value is not None and value > 0          # a silent None hid a broken Windows call (90286)
