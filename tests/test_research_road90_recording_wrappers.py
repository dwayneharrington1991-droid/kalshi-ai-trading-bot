"""Tests for recording-path wrappers. Synthetic gzip recordings only; originals are never written."""
import gzip
import hashlib
import json
import pytest
import research_road90_recording_wrappers as W

T = "KXBTC15M-TEST-15"


def _rec(t, rtype, msg=None, seq="ok"):
    r = {"received_at": t, "type": rtype, "seq_status": seq}
    if msg is not None:
        r["msg"] = msg
    return r


def _write(path, recs, truncate_tail=False):
    data = "".join(json.dumps(r) + "\n" for r in recs).encode("utf-8")
    raw = gzip.compress(data)
    if truncate_tail:
        raw = raw[: int(len(raw) * 0.9)]
    path.write_bytes(raw)
    import os, time
    old = time.time() - 3600  # finished recording, not one still being written
    os.utime(path, (old, old))
    return path


def _snapshot(t):
    return _rec(t, "orderbook_snapshot", {"market_ticker": T, "yes_dollars_fp": [[0.40, 20.0]],
                                          "no_dollars_fp": [[0.55, 30.0]], "clock": t})


def _delta(t, side, price, delta):
    return _rec(t, "orderbook_delta", {"market_ticker": T, "side": side, "price_dollars": price, "delta_fp": delta})


def _sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_registry_has_the_three_wrappers():
    assert set(W.REGISTRY) == {"integrity", "book_top_series", "reversal_baseline_120"}


def test_integrity_reports_a_complete_file(tmp_path):
    p = _write(tmp_path / "ws_1.jsonl.gz", [_snapshot(1.0), _delta(2.0, "yes", 0.41, 5.0)])
    out = W.integrity(p)
    assert out["status"] == "ok" and out["result"]["class"] == "READABLE_COMPLETE" and out["records"] == 2


def test_integrity_reports_a_truncated_file_without_repairing_it(tmp_path):
    recs = [_snapshot(1.0)] + [_delta(2.0 + i, "yes", 0.41, 1.0) for i in range(200)]
    p = _write(tmp_path / "ws_2.jsonl.gz", recs, truncate_tail=True)
    before = _sha(p)
    out = W.integrity(p)
    assert out["result"]["class"] in ("TRUNCATED_GZIP", "UNREADABLE")
    assert _sha(p) == before


def test_book_series_builds_top_of_book(tmp_path):
    p = _write(tmp_path / "ws_3.jsonl.gz", [_snapshot(1.0), _delta(2.0, "yes", 0.42, 3.0)])
    out = W.book_top_series(p, T)
    assert out["status"] == "ok"
    first = out["result"]["_series"][0]
    assert first["bid"] == 0.40 and first["ask"] == 0.45 and first["ask_size"] == 30.0


def test_book_series_abstains_when_ticker_is_absent(tmp_path):
    p = _write(tmp_path / "ws_4.jsonl.gz", [_snapshot(1.0)])
    out = W.book_top_series(p, "OTHER-TICKER")
    assert out["status"] == "abstain" and out["reason"] == "no_valid_top_of_book"


def test_reversal_baseline_is_insufficient_with_few_decisions_and_reports_no_rate(tmp_path):
    recs = [_snapshot(0.0)] + [_delta(float(i), "yes", 0.41, 0.0) for i in range(1, 60)]
    p = _write(tmp_path / "ws_5.jsonl.gz", recs)
    out = W.reversal_baseline(p, T, close_t=59.0)
    assert out["status"] == "insufficient"
    assert out["result"]["decisions"] < W.MIN_N
    assert "rate" not in json.dumps(out).lower()


def test_reversal_baseline_abstains_without_a_book(tmp_path):
    p = _write(tmp_path / "ws_6.jsonl.gz", [_rec(1.0, "connected")])
    out = W.reversal_baseline(p, T, close_t=100.0)
    assert out["status"] == "abstain"


def test_wrappers_never_modify_the_source(tmp_path):
    p = _write(tmp_path / "ws_7.jsonl.gz", [_snapshot(1.0), _delta(2.0, "yes", 0.41, 1.0)])
    before = _sha(p)
    W.integrity(p)
    W.book_top_series(p, T)
    W.reversal_baseline(p, T, close_t=50.0)
    assert _sha(p) == before


def test_scheduled_evaluation_abstains_without_cached_metadata(tmp_path):
    p = _write(tmp_path / "ws_8.jsonl.gz", [_snapshot(1.0), _delta(2.0, "yes", 0.41, 1.0)])
    out = W.scheduled_reversal_evaluation(p, cache_path=tmp_path / "none.json")
    assert out["per_ticker"][T]["status"] == "abstain"
    assert out["per_ticker"][T]["reason"] == "metadata_missing"


def test_scheduled_evaluation_uses_cached_official_close_time(tmp_path):
    import research_road90_market_meta as MM
    p = _write(tmp_path / "ws_9.jsonl.gz", [_snapshot(1.0), _delta(2.0, "yes", 0.41, 1.0)])
    cache = tmp_path / "m.json"
    MM.fetch_missing([T], cache_path=cache, fetch=lambda t: {"open_t": 0.0, "close_t": 60.0, "status": "x", "fetched_at": 0.0})
    out = W.scheduled_reversal_evaluation(p, cache_path=cache)
    assert out["per_ticker"][T]["status"] in ("ok", "insufficient")  # decisions counted; never a rate below the floor
    assert out["per_ticker"][T].get("reason") != "metadata_missing"
