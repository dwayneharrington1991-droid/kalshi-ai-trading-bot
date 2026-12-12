import hashlib
import json

import pytest

import research_road90_phase2_master_runner as r
from research_sledgehammer_cohort import Registry


def _plan():
    start = r.EARLIEST + 900
    return Registry("c" * 64, {"fit": (start, start + 1800),
                               "calibration": (start + 3600, start + 5400),
                               "prospective": (start + 7200, start + 9000)}, start + 5400)


def _raw(opened):
    decision = opened + 90
    producer = {"engine_id": "A", "engine_version": "fixture", "model_digest": "a" * 64,
                "market_ticker": "KX-1", "side": "yes", "decision_t": decision,
                "emitted_at": decision + 1, "input_receipts": {"book": decision},
                "horizon_s": 180, "probability": .65}
    return {"ticker": "KX-1", "side": "yes", "market_open": opened, "market_close": opened + 900,
            "decision_t": decision, "emitted_at": decision + 1, "label_known_at": decision + 180,
            "outcome_id": "bid_rise", "horizon_s": 180, "label": 1, "baseline": .55,
            "baseline_receipt": decision, "outputs": [{"outcome_id": "bid_rise", "record": producer}]}


def _packet(path, registry, phase, rows):
    rows_bytes = b"".join(r._json_bytes(row) + b"\n" for row in rows)
    (path / "master.jsonl").write_bytes(rows_bytes)
    manifest = {"schema": r.SCHEMA, "registry_sha256": registry.digest, "phase": phase, "outcome_id": "bid_rise",
                "horizon_s": 180, "rows": len(rows), "rows_sha256": hashlib.sha256(rows_bytes).hexdigest()}
    manifest_bytes = r._json_bytes(manifest)
    (path / "manifest.json").write_bytes(manifest_bytes)
    return hashlib.sha256(manifest_bytes).hexdigest()


def test_prospective_gate_precedes_all_file_reads(tmp_path):
    plan = _plan()
    with pytest.raises(ValueError, match="sealed"):
        r.load_phase(tmp_path / "nonexistent", "a" * 64, plan, "prospective", "bid_rise", 180,
                     plan.spans["prospective"][1] - 1)


def test_packet_binds_file_bytes_phase_and_unique_rows(tmp_path, monkeypatch):
    plan = _plan()
    monkeypatch.setattr(r, "guard_cohort", lambda p: None)
    raw = _raw(plan.spans["fit"][0])
    digest = _packet(tmp_path, plan, "fit", [raw])
    args = (tmp_path, digest, plan, "fit", "bid_rise", 180, plan.frozen + 1)
    row, = r.load_phase(*args)
    label, = r._adapt([row], "bid_rise", 180)
    assert label.frame.signals[0].outcome == "bid_rise"
    assert label.baseline_received_at == raw["decision_t"]

    with pytest.raises(ValueError, match="wrong phase"):
        r.load_phase(tmp_path, digest, plan, "calibration", "bid_rise", 180, plan.frozen + 1)
    (tmp_path / "master.jsonl").write_text("{}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="digest mismatch"):
        r.load_phase(*args)
    duplicate = _packet(tmp_path, plan, "fit", [raw, raw])
    with pytest.raises(ValueError, match="duplicate"):
        r.load_phase(tmp_path, duplicate, plan, "fit", "bid_rise", 180, plan.frozen + 1)


@pytest.mark.parametrize("kind", ["label_early", "future_baseline", "late_producer", "different_outcome"])
def test_noncausal_rows_are_refused(kind):
    plan = _plan()
    value = _raw(plan.spans["fit"][0])
    if kind == "label_early":
        value["label_known_at"] -= 1
    elif kind == "future_baseline":
        value["baseline_receipt"] += 1
    elif kind == "late_producer":
        value["outputs"][0]["record"]["emitted_at"] += 1
    else:
        value["outputs"][0]["outcome_id"] = "settlement"
    with pytest.raises(ValueError):
        r._row(value, plan.spans["fit"], "bid_rise", 180, plan.frozen + 1)


def test_immutable_publication(tmp_path):
    artifact = tmp_path / "frozen.json"
    r._new_file(artifact, b"first")
    with pytest.raises(FileExistsError):
        r._new_file(artifact, b"replace")
    assert artifact.read_bytes() == b"first"
    assert list(tmp_path.iterdir()) == [artifact]


def test_complete_registry_fit_freeze_and_released_assessment(tmp_path, monkeypatch, capsys):
    import sys
    from datetime import datetime, timezone

    t0 = int(r.EARLIEST) + 900
    spans = {"fit": (t0, t0 + 16 * 900),
             "calibration": (t0 + 18 * 900, t0 + 30 * 900),
             "prospective": (t0 + 32 * 900, t0 + 40 * 900)}
    registered = t0 + 31 * 900
    stamp = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()
    producer_a = {"name": "chart", "engine_id": "A", "engine_version": "fixture", "model_digest": "a" * 64}
    producer_b = {"name": "depth", "engine_id": "B", "engine_version": "fixture", "model_digest": "b" * 64}
    registry = {"schema": "sledgehammer-cohort.v1", "windows": {k: [stamp(s), stamp(e)] for k, (s, e) in spans.items()},
                "registered_at": stamp(registered), "protected_windows": {"older": [stamp(t0 - 3600), stamp(t0 - 900)]},
                "phase2_master": {"protocol_sha256": r.protocol_sha256(), "outcome_id": "bid_rise",
                                  "horizon_s": 180, "producers": [producer_a, producer_b]}}
    pinned = tmp_path / "registry.json"
    data = r._json_bytes(registry)
    pinned.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    plan = Registry(digest, spans, registered)
    packets = {}
    for phase, (begin, end) in spans.items():
        directory = tmp_path / phase
        directory.mkdir()
        rows = []
        for i, opened in enumerate(range(begin, end, 900)):
            row = _raw(opened)
            ticker, label = f"FIXTURE-{phase}-{i}", i % 2
            row.update(ticker=ticker, label=label, baseline=.50)
            first = row["outputs"][0]["record"]
            first.update(market_ticker=ticker, probability=.80 if label else .20)
            row["outputs"].append({"outcome_id": "bid_rise",
                                    "record": {**first, "engine_id": "B", "probability": .75 if label else .25,
                                               "model_digest": "b" * 64}})
            rows.append(row)
        packets[phase] = directory, _packet(directory, plan, phase, rows)
    monkeypatch.setattr(r, "preflight", lambda: None)
    monkeypatch.setattr(r, "guard_cohort", lambda _: None)
    now = [registered + 1]
    monkeypatch.setattr(r, "utc_now", lambda: now[0])
    artifact = tmp_path / "frozen.json"
    common = ["runner", None, "--registry", str(pinned), "--registry-sha256", digest, "--artifact", str(artifact)]
    def argv(mode, phases, pin=None):
        args = [*common]
        args[1] = mode
        for phase in phases:
            directory, sha = packets[phase]
            args += ["--" + phase, str(directory), "--" + phase + "-sha256", sha]
        if pin:
            args += ["--artifact-sha256", pin]
        monkeypatch.setattr(sys, "argv", args)

    argv("fit", ["fit", "calibration"])
    r.main()
    fitted = json.loads(capsys.readouterr().out)
    assert fitted["counts"] == {"fit": 16, "calibration": 12}
    frozen = artifact.read_bytes()
    argv("evaluate", ["prospective"], fitted["sha256"])
    with pytest.raises(SystemExit):
        r.main()
    assert "sealed" in capsys.readouterr().err
    now[0] = spans["prospective"][1]
    r.main()
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "PROSPECTIVE_RESEARCH_ONLY" and report["rows"] == 8
    assert artifact.read_bytes() == frozen
