import hashlib
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_registered_runner as runner  # noqa: E402
from research_sledgehammer_cohort import Registry  # noqa: E402


def saved(path, payload):
    raw = json.dumps(payload).encode()
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def test_tick_resumes_freeze_and_never_reads_prospective_early(tmp_path, monkeypatch):
    reg = tmp_path / "registry.json"
    registry_sha = saved(reg, {})
    plan = Registry(registry_sha, {"calibration": (0, 2), "prospective": (4, 8)}, 0)
    paths = {k: tmp_path / k for k in ("fit", "calibration", "prospective")}
    for p in paths.values():
        p.write_text(p.name)
    job = {"kind": "bid", "name": "bid-5", "delay": 5}
    job.update({k: {"path": str(path), "sha256": runner.digest(path)} for k, path in paths.items()})
    schedule = tmp_path / "schedule.json"
    sha = saved(schedule, {"schema": "sledgehammer-worker.v1", "registry": str(reg),
                           "registry_sha256": registry_sha, "adopted_registry_sha256": registry_sha, "jobs": [job]})
    monkeypatch.setattr(runner, "registry", lambda *_: plan)
    monkeypatch.setattr(runner, "verify_checkout", lambda *_: tmp_path)
    monkeypatch.setattr(runner, "preflight", lambda *_: None)
    calls = []

    def execute(job, stage, plan, checkout, output, expected, inputs, artifact=None):
        calls.append((stage, list(inputs)))
        checksums = {}
        output.mkdir()
        for name in ("report.json", "artifact.json") if stage == "freeze" else ("report.json",):
            checksums[name] = saved(output / name, {})
        saved(output / "receipt.json", {**expected, "checksums": checksums})
    monkeypatch.setattr(runner, "execute", execute)
    state = tmp_path / "state"

    def tick(t):
        return runner.tick(schedule, sha, state, now=lambda: t)["jobs"]["bid-5"]

    assert tick(1) == "WAITING_FOR_CALIBRATION"
    assert tick(3) == "FREEZE_COMPLETE"
    assert tick(3.5) == "WAITING_FOR_PROSPECTIVE"
    assert tick(7) == "WAITING_FOR_PROSPECTIVE"
    assert calls == [("freeze", ["fit", "calibration"])]
    assert tick(8) == tick(9) == "EVALUATE_COMPLETE"
    assert calls[-1] == ("evaluate", ["prospective"]) and len(calls) == 2
    (state / "bid-5.freeze" / "artifact.json").write_text("corrupt")
    assert tick(10) == "FAILED"
    assert "checkpoint checksum mismatch" in (state / "failures.jsonl").read_text()


def test_runtime_receipt_is_private_phase_bound_and_checksum_verified(tmp_path):
    data = tmp_path / "data"
    data.write_text("verified")
    receipt = tmp_path / "receipt.json"
    saved(receipt, {"path": str(data), "sha256": runner.digest(data), "registry_sha256": "pin", "phase": "fit"})
    receipt.chmod(0o600)
    spec = {"receipt": str(receipt)}
    assert runner.checked_input(spec, "pin", "fit")[0] == data
    with pytest.raises(ValueError, match="cohort mismatch"):
        runner.checked_input(spec, "pin", "calibration")
    data.write_text("changed")
    with pytest.raises(ValueError, match="checksum"):
        runner.checked_input(spec, "pin", "fit")


def test_lock_contention_and_worker_acknowledgment(tmp_path, monkeypatch):
    with runner.locked(tmp_path) as first:
        with runner.locked(tmp_path) as second:
            assert first and not second
    monkeypatch.delenv("SLEDGEHAMMER_OFFBOX_WORKER", raising=False)
    with pytest.raises(ValueError, match="off-box"):
        runner.preflight(tmp_path, runner.GIB)
