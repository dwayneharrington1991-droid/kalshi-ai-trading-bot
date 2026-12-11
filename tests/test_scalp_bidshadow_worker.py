import hashlib
import json
import sqlite3
import sys
import time
from pathlib import Path
from threading import Event

import pytest

from scripts import scalp_bidshadow as bid_logic, scalp_bidshadow_study as registered, scalp_bidshadow_v2 as durable
from scripts.scalp_bidshadow_worker import BufferedBidShadow

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

def _artifact(tmp_path):
    quantiles = {str(q): {"kind": "anchored_change", "fallback": delta, "buckets": {}}
                 for q, delta in ((.1, -.2), (.5, 0), (.9, .2))}
    path = tmp_path / "artifact.json"
    payload = {"schema": "sledgehammer.shadow.v1", "mode": "shadow_only", "delay": 5,
               "targets": {}, "bids": {"120": quantiles}}
    raw = json.dumps(payload).encode()
    path.write_bytes(raw)
    return path, hashlib.sha256(raw).hexdigest()


def _row(t):
    return {"quote_t": t, "ub": .40, "ua": .42, "db": .58, "da": .60,
            "ubs": 5, "uas": 5, "dbs": 5, "das": 5}


def make_study(tmp_path):
    artifact, sha = _artifact(tmp_path)
    plan = tmp_path / "study.json"
    raw = json.dumps({
        "schema": "bidshadow2-study.v1", "mode": "shadow_only",
        "start": "2030-01-01T00:00:00Z", "end": "2030-01-01T00:15:00Z",
        "registered_at": "2029-10-01T00:00:00Z",
        "protected_windows": {"other": ["2029-09-01T00:00:00Z", "2029-09-02T00:00:00Z"]},
        "artifact_sha256": sha,
        "code_sha256": {key: hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest()
                        for key, module in (("adapter", registered), ("recorder", durable), ("bid_logic", bid_logic))},
    }).encode()
    plan.write_bytes(raw)
    return registered.RegisteredBidShadow(plan, hashlib.sha256(raw).hexdigest(), artifact, tmp_path)


def test_contended_writer_cannot_delay_producer_and_queued_input_is_frozen(tmp_path, monkeypatch):
    study = make_study(tmp_path)
    study.step(study.start, None, None, False)
    blocker = sqlite3.connect(study.ledger)
    blocker.execute("BEGIN IMMEDIATE")
    entered = Event()
    real_step = study.step

    def blocked_step(*item):
        entered.set()
        real_step(*item)

    monkeypatch.setattr(study, "step", blocked_step)
    worker = BufferedBidShadow(study, capacity=16)
    market = {"ticker": "TEST", "opens": study.start}
    row = _row(0)
    try:
        assert worker.submit(study.start, market, row, True)
        assert entered.wait(1)
        started = time.perf_counter()
        for i in range(1, 10):
            assert worker.submit(study.start + i, market, _row(i), False)
        duration = time.perf_counter() - started
        print(f"9 submissions under real SQLite writer contention: {duration * 1000:.3f} ms")
        assert duration < .5
        assert worker.status()["processed"] == 0
        row["ua"] = .90
        assert not worker.close(timeout=.01)
    finally:
        blocker.close()
        assert worker.close(timeout=5)
    assert worker.status()["processed"] == 10
    assert worker.status()["stale"] == 9
    with sqlite3.connect(study.ledger) as db:
        assert db.execute("SELECT ask FROM bidshadow_decisions WHERE side='UP'").fetchone() == (.42,)


def test_queue_saturation_persists_incomplete_and_never_claims_study_complete(tmp_path, monkeypatch):
    study = make_study(tmp_path)
    entered, release = Event(), Event()
    step = study.step

    def stalled(*item):
        entered.set()
        assert release.wait(3)
        step(*item)

    monkeypatch.setattr(study, "step", stalled)
    worker = BufferedBidShadow(study, capacity=1)
    try:
        assert worker.submit(study.start, None, None, False)
        assert entered.wait(1)
        assert worker.submit(study.start + 1, None, None, False)
        assert not worker.submit(study.start + 2, None, None, False)
        assert not worker.submit(study.end, None, None, False)
        assert worker.status()["dropped"] == 1
    finally:
        release.set()
        assert not worker.close(timeout=3)
    assert "OBSERVATION_DROPPED" in study.ledger.with_suffix(".buffer-incomplete").read_text()
    resumed = BufferedBidShadow(make_study(tmp_path))
    assert resumed.submit(study.end, None, None, False)
    assert resumed.close(timeout=3)
    assert resumed.status()["finished"] and not resumed.status()["complete"]


def test_crash_marker_and_second_writer_guard_preserve_pending_outcomes(tmp_path):
    study = make_study(tmp_path)
    market = {"ticker": "TEST", "opens": study.start}
    study.step(study.start, market, _row(0), True)
    study.ledger.with_suffix(".buffer-running").write_text("interrupted\n")
    worker = BufferedBidShadow(make_study(tmp_path))
    with pytest.raises(BlockingIOError):
        BufferedBidShadow(make_study(tmp_path))
    assert worker.submit(study.end, None, None, False)
    assert worker.close(timeout=3)
    assert worker.status()["incomplete"] and worker.status()["pending"] == 0
    with sqlite3.connect(study.ledger) as db:
        assert db.execute("SELECT status, COUNT(*) FROM bidshadow_decisions GROUP BY status").fetchall() == [
            ("MISSED_ENTRY", 2)
        ]


def test_complete_study_requires_coverage_up_to_the_exclusive_boundary(tmp_path):
    study = make_study(tmp_path)
    worker = BufferedBidShadow(study, capacity=256)
    market = {"ticker": "TEST", "opens": study.start}
    assert worker.submit(study.start - 1, None, None, False)
    for elapsed in range(0, 900, 5):
        assert worker.submit(study.start + elapsed, market, _row(elapsed), True)
    assert worker.submit(study.end, None, None, False)
    assert not worker.submit(study.end + 1, None, None, False)
    assert worker.close(timeout=3)
    assert worker.status()["complete"]
    assert worker.status()["processed"] == 181
    assert worker.status()["pending"] == 0
    assert study.recorder.summary()["observed"] > 0



def test_recorder_failure_is_durable_and_cannot_be_reported_as_complete(tmp_path, monkeypatch):
    study = make_study(tmp_path)

    def broken(*item):
        raise sqlite3.OperationalError("test injected a busy database")

    monkeypatch.setattr(study, "step", broken)
    worker = BufferedBidShadow(study)
    assert worker.submit(study.start, None, None, False)
    assert not worker.close(timeout=3)
    assert worker.status()["recorder_error"] == "OperationalError"
    assert worker.status()["incomplete"]
    assert "RECORDER_ERROR" in study.ledger.with_suffix(".buffer-incomplete").read_text()


def test_abrupt_process_exit_releases_lock_and_never_invents_uncommitted_observation(tmp_path):
    import subprocess

    program = """
import os
from pathlib import Path
import runpy
import sys
import time

fixture = runpy.run_path(sys.argv[1])
study = fixture["make_study"](Path(sys.argv[2]))
accepted = fixture["BufferedBidShadow"](study)
market = {"ticker": "TEST", "opens": study.start}
assert accepted.submit(study.start, market, fixture["_row"](0), True)
deadline = time.monotonic() + 3
while accepted.status()["processed"] == 0 and time.monotonic() < deadline:
    time.sleep(.01)
os._exit(23 if accepted.status()["processed"] == 1 else 24)
"""
    child = subprocess.run([sys.executable, "-c", program, __file__, str(tmp_path)], timeout=6)
    assert child.returncode == 23
    study = make_study(tmp_path)
    recovered = BufferedBidShadow(study)
    assert recovered.submit(study.end, None, None, False)
    assert recovered.close(timeout=3)
    assert recovered.status()["incomplete"]
    assert recovered.study.recorder.summary()["missed_entry"] == 2


def test_private_mature_snapshot_preserves_exact_ledger_and_reports_pending(tmp_path):
    from research_bidshadow2_evaluate import evaluate, sha
    from research_bidshadow2_snapshot import capture

    study = make_study(tmp_path)
    study.step(study.start, {"ticker": "TEST", "opens": study.start}, _row(0), True)
    registration = tmp_path / "study.json"
    plan_digest = hashlib.sha256(registration.read_bytes()).hexdigest()
    dest = tmp_path / "snapshot.sqlite3"
    before = sha(study.ledger)
    with pytest.raises(ValueError, match="sealed"):
        capture(study.ledger, dest, registration, plan_digest, now=lambda: study.end - 1)
    assert not dest.exists()
    receipt = capture(study.ledger, dest, registration, plan_digest, now=lambda: study.end)
    assert receipt["pending"] == 2 and not receipt["pending_finalized"]
    assert sha(study.ledger) == before and sha(dest) == receipt["snapshot_sha256"]
    assert dest.stat().st_mode & 0o777 == 0o400
    report = evaluate(dest, receipt["snapshot_sha256"], json.loads(registration.read_text()), now=lambda: study.end)
    assert report["prediction_outcomes"] == {"PENDING": 2}
    with pytest.raises(ValueError, match="already exists"):
        capture(study.ledger, dest, registration, plan_digest, now=lambda: study.end)
    assert sha(dest) == receipt["snapshot_sha256"]


def test_snapshot_refuses_sidecars_and_wrong_ledger_identity(tmp_path):
    from research_bidshadow2_snapshot import capture

    study = make_study(tmp_path)
    study.step(study.start, None, None, False)
    registration = tmp_path / "study.json"
    plan_digest = hashlib.sha256(registration.read_bytes()).hexdigest()
    dest = tmp_path / "snapshot.sqlite3"
    with pytest.raises(ValueError, match="registered ledger"):
        capture(tmp_path / "other.sqlite3", dest, registration, plan_digest, now=lambda: study.end)
    Path(str(study.ledger) + "-journal").write_bytes(b"")
    with pytest.raises(ValueError, match="sidecars"):
        capture(study.ledger, dest, registration, plan_digest, now=lambda: study.end)
    assert not dest.exists()
