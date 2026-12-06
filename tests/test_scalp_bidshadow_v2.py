import hashlib
import json
from pathlib import Path

import pytest

from scripts import scalp_bidshadow as v1
from scripts.scalp_bidshadow_v2 import DurableBidShadow


def _artifact(tmp_path):
    buckets = {"0|0": -0.08, "1|0": -0.21, "2|0": -0.3, "3|0": -0.4, "4|0": -0.14}

    def quantile(fallback):
        return {
            "kind": "anchored_change",
            "fallback": fallback,
            "buckets": buckets,
        }

    artifact = {
        "schema": "sledgehammer.shadow.v1",
        "mode": "shadow_only",
        "delay": 5,
        "targets": {},
        "bids": {
            "120": {
                "0.1": quantile(-0.25),
                "0.5": quantile(-0.01),
                "0.9": quantile(0.18),
            }
        },
    }
    path = tmp_path / "artifact.json"
    raw = json.dumps(artifact).encode()
    path.write_bytes(raw)
    return path, hashlib.sha256(raw).hexdigest()


def _row(quote_t, up_bid=0.40, up_ask=0.42, size=5):
    return {
        "quote_t": quote_t,
        "ub": up_bid,
        "ua": up_ask,
        "ubs": size,
        "uas": size,
        "db": 1 - up_ask,
        "da": 1 - up_bid,
        "dbs": size,
        "das": size,
    }


def test_restart_restores_pending_labels_and_prevents_duplicate_slot_decisions(tmp_path):
    artifact, sha = _artifact(tmp_path)
    ledger = tmp_path / "bid-shadow-v2.sqlite3"
    market = {"ticker": "KXBTC15M-TEST", "opens": 0.0}

    first = DurableBidShadow(artifact, ledger, sha)
    first.step(30.5, market, _row(30.0), True)
    assert first.summary()["predictions"] == 2
    assert first.summary()["pending"] == 2

    restarted = DurableBidShadow(artifact, ledger, sha)
    assert len(restarted.pending) == 2
    assert restarted.last_slot == (market["ticker"], 1)
    restarted.step(31.0, market, _row(30.8), True)
    assert restarted.summary()["predictions"] == 2

    restarted.step(36.5, market, _row(36.0), True)
    after_entry_restart = DurableBidShadow(artifact, ledger, sha)
    assert all(record["entry"] == 0.42 for record in after_entry_restart.pending if record["side"] == "UP")
    assert all(record["entry_t"] == 36.0 for record in after_entry_restart.pending)

    after_entry_restart.step(161.5, market, _row(161.0, up_bid=0.50, up_ask=0.52), True)
    final = DurableBidShadow(artifact, ledger, sha)
    assert final.summary()["predictions"] == 4
    assert final.summary()["pending"] == 2
    assert final.summary()["observed"] == 2


def test_restart_persists_consumed_slot_even_without_a_qualifying_quote(tmp_path):
    artifact, sha = _artifact(tmp_path)
    ledger = tmp_path / "bid-shadow-v2.sqlite3"
    market = {"ticker": "KXBTC15M-EMPTY", "opens": 0.0}
    recorder = DurableBidShadow(artifact, ledger, sha)
    recorder.step(30.5, market, _row(30.0, size=0), True)
    assert recorder.summary()["predictions"] == 0

    restarted = DurableBidShadow(artifact, ledger, sha)
    restarted.step(31.0, market, _row(31.0), True)

    assert restarted.summary()["predictions"] == 0
    assert restarted.last_slot == (market["ticker"], 1)


def test_ledger_is_artifact_pinned_and_never_uses_v1_output(tmp_path):
    artifact, sha = _artifact(tmp_path)
    ledger = tmp_path / "bid-shadow-v2.sqlite3"
    DurableBidShadow(artifact, ledger, sha)

    changed = json.loads(artifact.read_text())
    changed["bids"]["120"]["0.1"]["fallback"] = -0.2
    other_artifact = tmp_path / "other-artifact.json"
    raw = json.dumps(changed).encode()
    other_artifact.write_bytes(raw)
    with pytest.raises(ValueError, match="different artifact"):
        DurableBidShadow(other_artifact, ledger, hashlib.sha256(raw).hexdigest())
    with pytest.raises(ValueError, match="frozen BIDSHADOW-1 output"):
        DurableBidShadow(artifact, v1.OUT_PATH, sha)


def test_restart_distinguishes_price_movement_from_no_fresh_ask(tmp_path):
    import sqlite3

    artifact, sha = _artifact(tmp_path)
    ledger = tmp_path / "bid-shadow-v2.sqlite3"
    market = {"ticker": "KXBTC15M-TEST", "opens": 0.0}
    recorder = DurableBidShadow(artifact, ledger, sha)
    recorder.step(30.5, market, _row(30.), True)
    recorder.step(35.25, market, _row(35.25), True)  # Earlier than actual lock + reaction.
    recorder.step(36.0, market, _row(36.0, up_ask=.5, up_bid=.4), True)
    recorder.step(37.0, market, _row(37.), False)  # Stale does not count, even in window.
    restarted = DurableBidShadow(artifact, ledger, sha)
    restarted.step(41., market, None, False)
    with sqlite3.connect(ledger) as db:
        rows = db.execute("SELECT side,status,outcome_reason FROM bidshadow_decisions ORDER BY side").fetchall()
    assert rows == [("DOWN", "PENDING", None),
                    ("UP", "MISSED_ENTRY", "price_above_limit")]


def test_no_executable_ask_and_future_quotes_are_not_entry_evidence(tmp_path):
    import sqlite3

    artifact, sha = _artifact(tmp_path)
    ledger = tmp_path / "bid-shadow-v2.sqlite3"
    market = {"ticker": "KXBTC15M-TEST", "opens": 0.0}
    recorder = DurableBidShadow(artifact, ledger, sha)
    recorder.step(30.5, market, _row(30.), True)
    recorder.step(36., market, _row(37.), True)
    recorder.step(37., market, _row(37.), False)
    recorder.step(41., market, None, False)
    with sqlite3.connect(ledger) as db:
        assert db.execute("SELECT DISTINCT outcome_reason FROM bidshadow_decisions").fetchall() == [
            ("no_fresh_executable_ask",)
        ]


def test_stale_exit_does_not_become_an_observed_outcome(tmp_path):
    artifact, sha = _artifact(tmp_path)
    recorder = DurableBidShadow(artifact, tmp_path / "bid-shadow-v2.sqlite3", sha)
    market = {"ticker": "KXBTC15M-TEST", "opens": 0.}
    recorder.step(30.5, market, _row(30.), True)
    recorder.step(36., market, _row(36.), True)
    recorder.step(161.5, market, _row(161.), False)
    recorder.step(167., market, None, False)
    assert recorder.summary()["observed"] == 0
    assert recorder.summary()["unobserved"] == 2


def test_registered_study_records_only_during_its_own_window(tmp_path, monkeypatch):
    from scripts import scalp_bidshadow_study as adapter
    from scripts import scalp_bidshadow_v2 as v2

    artifact, sha = _artifact(tmp_path)
    monkeypatch.setattr(adapter, "EARLIEST_OPEN", 0)

    def digest(path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    registration = {"schema": "bidshadow2-study.v1", "mode": "shadow_only",
                    "registered_at": "1970-01-01T00:00:01Z", "start": "1970-01-01T00:15:00Z",
                    "end": "1970-01-01T00:30:00Z", "artifact_sha256": sha,
                    "protected_windows": {"earlier": ["1970-01-01T00:00:00Z", "1970-01-01T00:15:00Z"]},
                    "code_sha256": {k: digest(m.__file__) for k, m in
                                    (("adapter", adapter), ("recorder", v2), ("bid_logic", v1))}}
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps(registration))
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    study = adapter.RegisteredBidShadow(plan, digest(plan), artifact, state)
    market = {"ticker": "KXBTC15M-TEST", "opens": 900.}
    study.step(800., market, _row(0.), True)
    assert not study.ledger.exists()
    study.step(930., market, _row(30.), True)
    assert study.recorder.summary()["pending"] == 2
    restarted = adapter.RegisteredBidShadow(plan, digest(plan), artifact, state)
    restarted.step(1800., {"ticker": "KXBTC15M-NEXT", "opens": 1800.}, _row(0.), True)
    assert restarted.recorder.summary()["missed_entry"] == 2
    restarted.step(1830., market, _row(30.), True)
    assert restarted.recorder.summary()["predictions"] == 2


def test_sealed_evaluation_and_matched_persistence_replay(tmp_path):
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import research_bidshadow2_evaluate as evaluate
    from scripts import scalp_bidshadow_study as adapter, scalp_bidshadow_v2 as v2

    artifact, sha = _artifact(tmp_path)
    snapshot = tmp_path / "bid-shadow-v2.sqlite3"
    spec = {"schema": "bidshadow2-study.v1", "mode": "shadow_only", "artifact_sha256": sha,
            "start": "1970-01-01T00:00:00Z", "end": "1970-01-01T00:15:00Z",
            "registered_at": "1969-12-31T23:55:00+00:00",
            "protected_windows": {"other": ["1970-01-01T00:15:00Z", "1970-01-01T00:30:00Z"]},
            "code_sha256": {k: evaluate.sha(m.__file__) for k,m in
                            (("adapter", adapter), ("recorder", v2), ("bid_logic", v1))}}
    with pytest.raises(ValueError, match="still sealed"):
        evaluate.evaluate(snapshot, "not read", spec, now=lambda: 899)
    book = {"ticker": "KXBTC15M-TEST", "opens": 0.}
    worker = DurableBidShadow(artifact, snapshot, sha)
    worker.step(30.5, book, _row(30.), True)
    worker.step(36., book, _row(36.), True)
    worker.step(161.5, book, _row(161., up_bid=.51, up_ask=.53), True)
    digest = evaluate.sha(snapshot)
    report = evaluate.evaluate(snapshot, digest, spec, now=lambda: 900)
    assert report["prediction_outcomes"]["OBSERVED"] == 2
    assert report["observed_markets"] == 1
    assert report["matched_bid_persistence_mae"] == pytest.approx(.11)
    assert evaluate.sha(snapshot) == digest
    invalid = {**spec, "protected_windows": {"overlap": ["1970-01-01T00:00:00Z", "1970-01-01T00:15:00Z"]}}
    with pytest.raises(ValueError, match="overlaps protected"):
        evaluate.evaluate(snapshot, "not read", invalid, now=lambda: 900)
