"""Checksum-pinned, off-box runner for a newly registered Phase Two MASTER study."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile

from registry_fingerprints import closure
from research_engine_c_streamed import preflight
from research_master_coordination import guard_cohort
from research_road90_engine_interface import EngineOutput
from research_sledgehammer_cohort import registry, utc_now

EARLIEST = datetime.fromisoformat("2026-12-17T18:00:00+00:00").timestamp()
MAX_MANIFEST_BYTES = 64 * 1024
MAX_PACKET_BYTES = 32 * 1024 * 1024
MAX_ROW_BYTES = 128 * 1024
MAX_ROWS = 12_000
MAX_ARTIFACT_BYTES = 4 * 1024 * 1024
HEX = re.compile("[0-9a-f]{64}")
SCHEMA = "road90-phase2-master-packet/1"


def protocol_sha256():
    return hashlib.sha256(_json_bytes(closure((Path(__file__).stem,)))).hexdigest()


def _json_bytes(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _num(value):
    return (type(value) in (int, float) and abs(value) <= 10**12 and math.isfinite(value))


def _pinned(path, sha, cap):
    if not isinstance(sha, str) or not HEX.fullmatch(sha) or path.is_symlink():
        raise ValueError("invalid file digest or symlink")
    with path.open("rb") as stream:
        blob = stream.read(cap + 1)
    if len(blob) > cap or hashlib.sha256(blob).hexdigest() != sha:
        raise ValueError(f"file exceeds size bound or digest mismatch: {path.name}")
    return blob


def _new_file(path, blob):
    """Publish a complete immutable result, failing if the destination exists."""
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".road90-", delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(blob)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.link(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@dataclass(frozen=True)
class PacketRow:
    ticker: str
    side: str
    decision: float
    emitted: float
    label: int | None
    known: float | None
    outputs: tuple[EngineOutput, ...]
    regime: str | None
    regime_receipt: float | None
    baseline: float | None
    baseline_receipt: float | None


def _row(value, span, target, horizon, now):
    lo, hi = span
    ticker, side = value["ticker"], value["side"]
    opened, closed = value["market_open"], value["market_close"]
    decision, emitted, known = (value[k] for k in ("decision_t", "emitted_at", "label_known_at"))
    outcome, label = value["outcome_id"], value["label"]
    if (not isinstance(ticker, str) or not ticker or len(ticker) > 128 or side not in ("yes", "no")
            or outcome != target or value["horizon_s"] != horizon
            or (label is not None and (type(label) is not int or label not in (0, 1)))):
        raise ValueError("row identity or label disagrees with registered target")
    if (not all(_num(x) for x in (opened, closed, decision, emitted))
            or opened % 900 or closed != opened + 900
            or not lo <= opened <= decision < closed <= hi or decision + horizon > closed
            or not decision <= emitted < decision + horizon):
        raise ValueError("row is outside the phase or has invalid point-in-time evidence")
    if label is None:
        if known is not None:
            raise ValueError("unresolved labels must not carry a known timestamp")
    elif not _num(known) or not decision + horizon <= known <= now or (target == "settlement" and known < closed):
        raise ValueError("row is outside the phase or has invalid point-in-time evidence")
    raw_outputs = value["outputs"]
    if not isinstance(raw_outputs, list) or len(raw_outputs) > 40:
        raise ValueError("invalid producer packet size")
    if any(not isinstance(entry, dict) or entry.get("outcome_id") != target for entry in raw_outputs):
        raise ValueError("each producer must attest the exact forecast target")
    outputs = tuple(EngineOutput(**entry["record"]) for entry in raw_outputs)
    for output in outputs:
        output.validate()
        if ((output.market_ticker, output.side, output.decision_t, output.horizon_s)
                != (ticker, side, decision, horizon) or output.emitted_at > emitted):
            raise ValueError("producer evidence is mismatched or late")
    regime, regime_receipt = value.get("regime"), value.get("regime_receipt")
    if regime is not None and (not isinstance(regime, str) or not regime.strip() or len(regime) > 40
                               or not _num(regime_receipt) or regime_receipt > decision):
        raise ValueError("regime is invalid or unavailable at decision")
    baseline, baseline_receipt = value.get("baseline"), value.get("baseline_receipt")
    if baseline is not None and (not _num(baseline) or not 0 <= baseline <= 1
                                 or not _num(baseline_receipt) or baseline_receipt > decision):
        raise ValueError("baseline is invalid or unavailable at decision")
    return PacketRow(ticker, side, decision, emitted, label, known, outputs, regime, regime_receipt, baseline, baseline_receipt)


def load_phase(folder, manifest_sha, plan, phase, target, horizon, now):
    # Gate before reading any manifest or packet bytes.
    if phase not in plan.spans or not _num(now) or any(lo < EARLIEST for lo, _ in plan.spans.values()):
        raise ValueError("phase or conservative protection boundary is invalid")
    if phase == "prospective":
        allowed = now >= plan.spans["prospective"][1]
    else:
        allowed = max(plan.frozen, plan.spans["calibration"][1]) <= now < plan.spans["prospective"][0]
    if not allowed:
        raise ValueError("phase is sealed or outside its registered processing window")
    guard_cohort(plan)
    manifest = json.loads(_pinned(folder / "manifest.json", manifest_sha, MAX_MANIFEST_BYTES))
    if (manifest.get("schema") != SCHEMA or manifest.get("registry_sha256") != plan.digest
            or manifest.get("phase") != phase or manifest.get("outcome_id") != target
            or manifest.get("horizon_s") != horizon):
        raise ValueError("packet manifest has the wrong phase, registry or target")
    blob = _pinned(folder / "master.jsonl", manifest.get("rows_sha256"), MAX_PACKET_BYTES)
    lines = blob.splitlines()
    if not 0 < len(lines) <= MAX_ROWS or manifest.get("rows") != len(lines):
        raise ValueError("packet row count exceeds registered bounds or disagrees with manifest")
    rows, seen = [], set()
    market_times = {}
    for line in lines:
        if len(line) > MAX_ROW_BYTES:
            raise ValueError("row exceeds packet bounds")
        value = json.loads(line)
        row = _row(value, plan.spans[phase], target, horizon, now)
        key = (row.ticker, row.side, row.decision)
        opening = value["market_open"]
        if key in seen or market_times.setdefault(row.ticker, opening) != opening:
            raise ValueError("duplicate decision or ambiguous market identity")
        seen.add(key)
        rows.append(row)
    return rows


def _settings(path, digest):
    raw = json.loads(_pinned(path, digest, MAX_MANIFEST_BYTES))
    plan = registry(path, digest)
    settings = raw["phase2_master"]
    if (settings.get("protocol_sha256") != protocol_sha256()
            or not isinstance(settings.get("outcome_id"), str) or not settings["outcome_id"]
            or type(settings.get("horizon_s")) is not int or not 0 < settings["horizon_s"] <= 900
            or not isinstance(settings.get("producers"), list) or not 2 <= len(settings["producers"]) <= 40):
        raise ValueError("invalid registered MASTER settings or source fingerprint")
    return plan, settings


def _adapt(rows, target, horizon):
    import research_road90_master_system as model
    return [model.Label(
        model.Frame(model.DecisionKey(row.ticker, row.side, target, horizon, row.decision),
                    row.emitted, tuple(model.Signal(target, output) for output in row.outputs), row.regime, row.regime_receipt),
        row.label, row.known, row.baseline, row.baseline_receipt,
    ) for row in rows]


def main():
    import research_road90_master_system as model

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("fit", "evaluate"))
    parser.add_argument("--registry", type=Path, required=True)
    parser.add_argument("--registry-sha256", required=True)
    parser.add_argument("--artifact", type=Path, required=True)
    for name in ("fit", "calibration", "prospective"):
        parser.add_argument(f"--{name}", type=Path)
        parser.add_argument(f"--{name}-sha256")
    parser.add_argument("--artifact-sha256")
    a = parser.parse_args()
    try:
        preflight()
        plan, spec = _settings(a.registry, a.registry_sha256)
        target, horizon = spec["outcome_id"], spec["horizon_s"]
        now = utc_now()
        if a.mode == "fit":
            if not all((a.fit, a.fit_sha256, a.calibration, a.calibration_sha256)):
                raise ValueError("fit and calibration manifests are required")
            fitted, calibrated = (
                _adapt(load_phase(path, sha, plan, phase, target, horizon, now), target, horizon)
                for path, sha, phase in ((a.fit, a.fit_sha256, "fit"),
                                         (a.calibration, a.calibration_sha256, "calibration")))
            result = model.fit(fitted, calibrated, [model.Producer(**item) for item in spec["producers"]],
                               outcome=target, horizon_s=horizon)
            with tempfile.TemporaryDirectory(dir=a.artifact.parent) as temp:
                saved = Path(temp) / "master.json"
                model.save(result, saved)
                payload = json.loads(saved.read_bytes())
            frozen_at = utc_now()
            if not now <= frozen_at < plan.spans["prospective"][0]:
                raise ValueError("model missed the prospective freeze deadline")
            blob = _json_bytes({"schema": SCHEMA, "registry_sha256": plan.digest,
                                "frozen_at": frozen_at, "fit_manifest": a.fit_sha256,
                                "calibration_manifest": a.calibration_sha256, "payload": payload})
            if len(blob) > MAX_ARTIFACT_BYTES:
                raise ValueError("artifact exceeds resource bound")
            _new_file(a.artifact, blob)
            report = {"status": "FROZEN_RESEARCH_ONLY", "sha256": hashlib.sha256(blob).hexdigest(),
                      "counts": {"fit": len(fitted), "calibration": len(calibrated)}}
        else:
            if not all((a.prospective, a.prospective_sha256, a.artifact_sha256)):
                raise ValueError("prospective manifest and frozen artifact digests are required")
            frozen = json.loads(_pinned(a.artifact, a.artifact_sha256, MAX_ARTIFACT_BYTES))
            if (frozen.get("schema") != SCHEMA or frozen.get("registry_sha256") != plan.digest
                    or not _num(frozen.get("frozen_at"))
                    or not max(plan.frozen, plan.spans["calibration"][1]) <= frozen["frozen_at"] < plan.spans["prospective"][0]):
                raise ValueError("artifact is not frozen against this registry")
            assessed = _adapt(load_phase(a.prospective, a.prospective_sha256, plan, "prospective",
                                         target, horizon, now), target, horizon)
            with tempfile.TemporaryDirectory() as temp:
                path = Path(temp) / "model.json"
                payload = _json_bytes(frozen["payload"])
                path.write_bytes(payload)
                trained = model.load(path, hashlib.sha256(payload).hexdigest())
            report = {"status": "PROSPECTIVE_RESEARCH_ONLY", "rows": len(assessed),
                      "metrics": model.evaluate(trained, assessed)}
        print(_json_bytes(report).decode("utf-8"))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
