"""Offline integration tests. All data and notification transports are synthetic."""
from dataclasses import replace
import hashlib
import sqlite3

import pytest

import research_road90_flip_monitor as flip
import research_road90_learning_pipeline as learn
import research_road90_sell_monitor as sell
from research_road90_monitor_artifact import DATA_NOT_BEFORE, TrainingRow
from research_road90_shadow_outbox import MockTransport, Outbox
from research_road90_shadow_scanner import ArtifactSpec, Forecast, Scanner, Scope, SideQuote, Snapshot

PIN = "a" * 64
T = DATA_NOT_BEFORE + 900


def test_two_sides_durable_scan_to_trimmed_mock_outbox(tmp_path):
    scope = Scope("executable_bid_above_target", 180, "bid_at_least", .65)
    spec = ArtifactSpec("synthetic-model", PIN, "b" * 64, scope, True, .7)
    path = tmp_path / "scanner.sqlite"
    quote = SideQuote(.38, .40, 4, 4, T + 1, T + 1)
    tick = Snapshot("KX-SYNTH", T, T + 900, T + 2, quote, quote)

    def predict(snap, side, artifact):
        return Forecast(snap.market_ticker, side, snap.decision_t, artifact.model_digest, scope,
                        .80 if side == "UP" else .20, (T + 1,), .66, 30, .05)

    recs = Scanner(path, [spec]).ingest(tick, predict, emitted_at=T + 2)
    assert [r.side for r in recs] == ["UP", "DOWN"]
    assert recs[0].call == "positive" and recs[1].call == "negative"
    assert all(not r.alert and not r.order for r in recs)
    assert Scanner(path, [spec]).ingest(tick, predict, emitted_at=T + 2) == []
    with sqlite3.connect(path) as db, pytest.raises(sqlite3.IntegrityError, match="immutable"):
        db.execute("DELETE FROM predictions")

    queue = Outbox(tmp_path / "outbox.sqlite", {"SCALP_CALL": [PIN]})
    assert queue.put_scan(recs[0], now=T + 2) == "queued"
    assert queue.put_scan(recs[0], now=T + 2) == "duplicate"
    assert queue.put_scan(recs[1], now=T + 2) == "suppressed"
    mock = MockTransport()
    assert queue.drain_mock(mock, now=T + 2.5)[0]["latency_s"] == .5
    assert len(mock.sent[0].splitlines()) == 3
    assert queue.drain_mock(mock, now=T + 3) == []
    with pytest.raises(ValueError, match="mock transport"):
        queue.drain_mock(object(), now=T + 3)


def _quotes(until):
    return [{"t": t, "quote_age": 0., "ub": .38, "ua": .40, "ubs": 4., "uas": 4.,
             "db": .60, "da": .62, "dbs": 4., "das": 4.} for t in range(until)]


def test_trained_flip_freeze_and_monitor_keeps_unavailable_heads_explicit(tmp_path):
    def phase(offset):
        return [TrainingRow(f"M-{offset}-{i}", T + offset + i * 900, T + offset + i * 900 + 200,
                            tuple(float(i % 2) for _ in flip.FEATURES), float(i % 2))
                for i in range(32)]
    params = {"family": "flip", "horizon_s": 15, "threshold": .60}
    raw = flip.freeze(params, phase(0), phase(40_000), phase(80_000), PIN)
    artifact = tmp_path / "flip.json"
    artifact.write_bytes(raw)
    sha = hashlib.sha256(raw).hexdigest()
    with pytest.raises(ValueError):
        flip.load(artifact, PIN)
    head = flip.load(artifact, sha)
    assert head.qualified and head.assessment_markets == 32
    opened = T + 120_000
    forecasts = flip.assess("KX-SYNTH", "UP", opened, opened + 900, opened + 60, _quotes(62), {15: head})
    assert len(forecasts) == 8 and all(not r["order"] and not r["alert"] for r in forecasts)
    assert next(r for r in forecasts if r["horizon_s"] == 20)["abstention_reason"] == "NO_QUALIFIED_PINNED_HEAD"


def test_sell_arrival_uses_partial_actual_depth_and_reports_remaining_position():
    pos = sell.Position("fixture", "KX-SYNTH", "UP", T, T + 900, T + 30, T + 33, .3, 5., .04, 1.)
    raw = _quotes(80)
    raw[63]["ubs"] = 2.25
    assert sell.mature(pos, T + 60, 3, T + 62, raw)["status"] == "PENDING"
    fill = sell.mature(pos, T + 60, 3, T + 64, raw)
    assert fill["status"] == "PARTIAL" and fill["filled_quantity"] == 2.25
    assert fill["remaining_quantity"] == 2.75
    assert sell.assess(replace(pos, origin="unknown"), T + 61, raw, None)["eligible"] is False


def test_learning_worker_is_offbox_and_stop_precedes_any_input(tmp_path, monkeypatch):
    monkeypatch.delenv("SLEDGEHAMMER_OFFBOX_WORKER", raising=False)
    with pytest.raises(ValueError, match="off-box"):
        learn.tick(tmp_path / "missing", PIN, tmp_path / "in", tmp_path / "state")
    monkeypatch.setenv("SLEDGEHAMMER_OFFBOX_WORKER", "1")
    stop = tmp_path / "stop"
    stop.touch()
    monkeypatch.setattr(learn, "STOP", stop)
    assert learn.tick(tmp_path / "missing", PIN, tmp_path / "in", tmp_path / "state") == {
        "status": "EMERGENCY_STOP", "jobs": {}}
    assert not (tmp_path / "state").exists()


def test_learning_tick_publishes_once_and_waits_for_prospective_release(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    import json

    from research_sledgehammer_cohort import Registry

    pin, code = "b" * 64, "c" * 40
    spans = {"fit": (T, T + 900), "calibration": (T + 1800, T + 2700),
             "prospective": (T + 3600, T + 4500)}
    plan = Registry(pin, spans, T + 2800)
    job = learn._spec({"name": "master", "kind": "master_phase2"}, {})
    monkeypatch.setenv("SLEDGEHAMMER_OFFBOX_WORKER", "1")
    monkeypatch.setattr(learn, "STOP", tmp_path / "stop")
    monkeypatch.setattr(learn, "_plan", lambda *_: (plan, {"code_commit": code}, [job], b"fixture registry"))
    monkeypatch.setattr(learn, "_preflight", lambda *_: None)
    inbox, state = tmp_path / "in", tmp_path / "state"

    def deposit(phase):
        root = inbox / phase
        packet = root / "master-phase"
        packet.mkdir(parents=True)
        payloads = {"master-phase/manifest.json": b"{}",
                    "master-phase/master.jsonl": b'{"fixture":true}\n'}
        for key, value in payloads.items():
            (root / key).write_bytes(value)
        since, end = (datetime.fromtimestamp(t, timezone.utc).isoformat() for t in spans[phase])
        manifest = {"schema": "sledgehammer-phase-export.v1", "registry_sha256": pin, "phase": phase,
                    "code_commit": code, "since": since, "until_exclusive": end,
                    "files": {k: {"bytes": len(v), "sha256": hashlib.sha256(v).hexdigest()}
                              for k, v in payloads.items()}}
        raw = json.dumps(manifest).encode()
        (root / "phase_manifest.json").write_bytes(raw)
        (root / "DONE").write_text(hashlib.sha256(raw).hexdigest(), encoding="ascii")

    commands = []
    def child(command, limit, _):
        commands.append(command)
        assert limit > 0
        artifact = __import__("pathlib").Path(command[command.index("--artifact") + 1])
        if "fit" in command:
            artifact.write_bytes(b'{"frozen":true}')
            return {"status": "FROZEN_RESEARCH_ONLY", "sha256": hashlib.sha256(artifact.read_bytes()).hexdigest()}
        assert "--prospective" in command and artifact.read_bytes() == b'{"frozen":true}'
        return {"status": "PROSPECTIVE_RESEARCH_ONLY", "rows": 1}

    monkeypatch.setattr(learn, "_child", child)
    def status(now):
        return learn.tick(tmp_path / "registry", pin, inbox, state, now=lambda: now)["jobs"]["master"]

    assert status(T + 2700) == "WAITING_FOR_CALIBRATION"
    for phase in ("fit", "calibration"):
        deposit(phase)
    assert status(T + 2801) == "FREEZE_COMPLETE"
    assert status(T + 4000) == "WAITING_FOR_PROSPECTIVE"
    assert len(commands) == 1
    deposit("prospective")
    assert status(T + 4500) == "EVALUATE_COMPLETE"
    assert status(T + 4501) == "EVALUATE_COMPLETE" and len(commands) == 2
