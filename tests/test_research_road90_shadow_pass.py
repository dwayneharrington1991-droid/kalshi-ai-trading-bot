"""Persistent shadow pass gates (R90-192): emergency stop, single instance, no-data cases, isolated load failures."""
import gzip
import json
import pytest
import research_road90_shadow_pass as SPASS
import research_road90_eligibility as ELIG


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    monkeypatch.setattr(SPASS, "HEARTBEAT", tmp_path / "hb.jsonl")
    monkeypatch.setattr(ELIG, "emergency_stopped", lambda: False)


def test_emergency_stop_reads_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(ELIG, "emergency_stopped", lambda: True)
    assert SPASS.one_pass(recording_dir=tmp_path, out_dir=tmp_path, lock=tmp_path / "l.lock")["status"] == "emergency_stop"


def test_second_pass_while_locked_is_skipped(monkeypatch, tmp_path):
    def busy(path=None):
        raise RuntimeError("held")
    monkeypatch.setattr(ELIG, "acquire_lock", busy)
    assert SPASS.one_pass(recording_dir=tmp_path, out_dir=tmp_path, lock=tmp_path / "l.lock")["status"] == "skipped_duplicate"


def test_no_recording_is_reported(monkeypatch, tmp_path):
    monkeypatch.setattr(SPASS, "RECORD_DIR", tmp_path / "empty")
    r = SPASS.one_pass(recording_dir=tmp_path, out_dir=tmp_path, lock=tmp_path / "l.lock")
    assert r["status"] == "no_recording"


def test_no_decision_time_without_130_s_of_history(monkeypatch, tmp_path):
    rec = tmp_path / "ws_1.jsonl.gz"
    with gzip.open(rec, "wt", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "orderbook_snapshot", "received_at": 100.0,
                             "msg": {"market_ticker": "KX-1", "yes_dollars_fp": [["0.4", "1"]],
                                     "no_dollars_fp": [["0.5", "1"]]}}) + "\n")
        fh.write(json.dumps({"type": "ticker", "received_at": 110.0, "msg": {}}) + "\n")
    monkeypatch.setattr(SPASS, "RECORD_DIR", tmp_path)
    r = SPASS.one_pass(recording_dir=tmp_path, out_dir=tmp_path, lock=tmp_path / "l.lock",
                       forecasters_fn=lambda: ({}, {}))
    assert r["status"] == "no_decision_time"


def test_a_failed_forecaster_load_is_reported_and_does_not_stop_others():
    loaded, failed = SPASS._load_forecasters(("no_such_model",))
    assert loaded == {} and "no_such_model" in failed


def test_older_market_with_enough_history_is_used_when_newest_is_too_new(tmp_path):
    rec = tmp_path / "ws_2.jsonl.gz"
    snap = {"yes_dollars_fp": [["0.4", "1"]], "no_dollars_fp": [["0.5", "1"]]}
    with gzip.open(rec, "wt", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "orderbook_snapshot", "received_at": 100.0,
                             "msg": {**snap, "market_ticker": "KX-OLD"}}) + "\n")
        fh.write(json.dumps({"type": "orderbook_snapshot", "received_at": 400.0,
                             "msg": {**snap, "market_ticker": "KX-NEW"}}) + "\n")
        fh.write(json.dumps({"type": "ticker", "received_at": 420.0, "msg": {}}) + "\n")
    ticker, ticks = SPASS._select_ticks(rec)
    assert ticker == "KX-OLD" and ticks and all(t >= 230.0 for t in ticks)
