from dataclasses import asdict, replace
from datetime import datetime, timezone
import hashlib
import json
import sys

import pytest

import research_road90_flip_gate_runner as r
import research_road90_learning_pipeline as learn
from research_road90_flip_gate import Observation, Scope
from research_sledgehammer_cohort import Registry


PIN = "b" * 64
SCOPE = Scope(PIN, 15, 2, 5, 10, 1)
T = int(r.EARLIEST) + 900


def _packet(path, plan, phase):
    path.mkdir()
    begin, _ = plan.spans[phase]
    row = Observation(phase, begin, "UP", begin + 60, begin + 61, PIN, 15, .95,
                      .01, False, None, None, begin + 95)
    raw = r._json_bytes(asdict(row)) + b"\n"
    (path / "warnings.jsonl").write_bytes(raw)
    manifest = r._json_bytes({"schema": r.SCHEMA, "registry_sha256": plan.digest, "phase": phase,
                              "scope": asdict(SCOPE), "rows": 1, "rows_sha256": hashlib.sha256(raw).hexdigest()})
    (path / "manifest.json").write_bytes(manifest)
    return path, hashlib.sha256(manifest).hexdigest()


def test_runner_never_opens_sealed_packets_and_keeps_failed_qualification(tmp_path, monkeypatch, capsys):
    stamp = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()
    begin = {"fit": (T, T + 900), "calibration": (T + 1800, T + 2700),
             "prospective": (T + 3600, T + 4500)}
    frozen = T + 1000
    spec = {"schema": "sledgehammer-cohort.v1", "registered_at": stamp(frozen),
            "windows": {phase: [stamp(a), stamp(b)] for phase, (a, b) in begin.items()},
            "protected_windows": {"different": [stamp(T - 7200), stamp(T - 3600)]},
            "flip_qualification_90229": {"protocol_sha256": r.protocol_sha256(), "scope": asdict(SCOPE),
                                        "model_frozen_at": frozen - 10}}
    raw = r._json_bytes(spec)
    registry_file = tmp_path / "registry"
    registry_file.write_bytes(raw)
    pin = hashlib.sha256(raw).hexdigest()
    plan = Registry(pin, begin, frozen)
    model = tmp_path / "gate"
    monkeypatch.setattr(r, "preflight", lambda: None)
    monkeypatch.setattr(r, "guard_cohort", lambda _: None)
    now = [T + 2700]
    monkeypatch.setattr(r, "utc_now", lambda: now[0])
    cal, cal_sha = _packet(tmp_path / "cal", plan, "calibration")
    later, later_sha = _packet(tmp_path / "test", plan, "prospective")

    common = ["--registry", str(registry_file), "--registry-sha256", pin, "--artifact", str(model)]
    monkeypatch.setattr(sys, "argv", ["runner", "freeze", *common, "--calibration", str(cal), "--calibration-sha256", cal_sha])
    r.main()
    result = json.loads(capsys.readouterr().out)
    assert result["eligibility"] == "INSUFFICIENT_USABLE_PRECISION"
    monkeypatch.setattr(sys, "argv", ["runner", "evaluate", *common, "--artifact-sha256", result["sha256"],
                                      "--prospective", str(later), "--prospective-sha256", later_sha])
    with pytest.raises(SystemExit):
        r.main()
    assert "sealed" in capsys.readouterr().err
    now[0] = T + 4500
    r.main()
    score = json.loads(capsys.readouterr().out)
    assert score["metrics"]["called_markets"] == 0 and score["metrics"]["abstained_markets"] == 1


def test_learning_job_is_allowlisted_and_uses_qualification_manifest(tmp_path):
    spec = learn._spec({"name": "flip-confirm", "kind": "flip_qualification"}, {})
    path = tmp_path / "phase"
    command = learn._command(spec, "freeze", tmp_path / "registry", PIN,
                             {"calibration": {"flip-qualification": (path, PIN)}}, tmp_path / "gate", None)
    assert "research_road90_flip_gate_runner.py" in command[2]
    assert "freeze" in command and "--calibration" in command
    assert "--fit" not in command and "--prospective" not in command
