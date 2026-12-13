"""Run a separately registered FLIP qualification and a later sealed assessment."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import hashlib
import json
from pathlib import Path

from registry_fingerprints import closure
from research_engine_c_streamed import preflight
from research_master_coordination import guard_cohort
from research_road90_flip_gate import EntryReceipt, Gate, Observation, Scope, assess, qualify
from research_road90_phase2_master_runner import (
    EARLIEST, MAX_ARTIFACT_BYTES, MAX_MANIFEST_BYTES, MAX_PACKET_BYTES, _json_bytes, _new_file, _num, _pinned,
)
from research_sledgehammer_cohort import registry, utc_now

SCHEMA = "road90-flip-qualification/1"


def protocol_sha256():
    return hashlib.sha256(_json_bytes(closure((Path(__file__).stem,)))).hexdigest()


def _phase(root, pin, plan, phase, scope, now):
    begin, end = plan.spans[phase]
    if phase not in ("calibration", "prospective") or begin < EARLIEST or now < end:
        raise ValueError("FLIP qualification or assessment is still sealed")
    manifest = json.loads(_pinned(root / "manifest.json", pin, MAX_MANIFEST_BYTES))
    if (manifest.get("schema") != SCHEMA or manifest.get("registry_sha256") != plan.digest
            or manifest.get("phase") != phase or manifest.get("scope") != asdict(scope)):
        raise ValueError("FLIP phase manifest is not bound to the registered model and target")
    raw = _pinned(root / "warnings.jsonl", manifest["rows_sha256"], MAX_PACKET_BYTES)
    lines = raw.splitlines()
    if not 0 < len(lines) <= 50_000 or manifest["rows"] != len(lines):
        raise ValueError("invalid warning packet size")
    result = []
    for line in lines:
        data = json.loads(line)
        entry = data.pop("entry", None)
        row = Observation(**data, entry=EntryReceipt(**entry) if entry is not None else None)
        if not (_num(row.opened_at) and begin <= row.opened_at and row.opened_at + 900 <= end):
            raise ValueError("warning lies outside its admitted phase")
        result.append(row)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("freeze", "evaluate"))
    parser.add_argument("--registry", required=True, type=Path)
    parser.add_argument("--registry-sha256", required=True)
    parser.add_argument("--artifact", required=True, type=Path)
    parser.add_argument("--artifact-sha256")
    for phase in ("calibration", "prospective"):
        parser.add_argument("--" + phase, type=Path)
        parser.add_argument("--" + phase + "-sha256")
    a = parser.parse_args()
    try:
        preflight()
        plan = registry(a.registry, a.registry_sha256)
        guard_cohort(plan)
        raw = _pinned(a.registry, plan.digest, MAX_MANIFEST_BYTES)
        spec = json.loads(raw)["flip_qualification_90229"]
        source_frozen = spec["model_frozen_at"]
        if (not _num(source_frozen) or source_frozen >= plan.spans["calibration"][0]
                or plan.frozen >= plan.spans["calibration"][0]
                or any(begin < EARLIEST for begin, _ in plan.spans.values())
                or spec["protocol_sha256"] != protocol_sha256()):
            raise ValueError("warning model and scope must be pinned before the qualification phase")
        scope = Scope(**spec["scope"])
        scope.validate()
        now = utc_now()
        if a.mode == "freeze":
            if not a.calibration or not a.calibration_sha256 or now >= plan.spans["prospective"][0]:
                raise ValueError("only a released qualification packet in its freeze window is allowed")
            selected, counts = qualify(_phase(a.calibration, a.calibration_sha256, plan, "calibration", scope, now), scope)
            frozen_at = utc_now()
            if not now <= frozen_at < plan.spans["prospective"][0]:
                raise ValueError("qualification finished after the prospective freeze deadline")
            frozen = {"schema": SCHEMA, "registry_sha256": plan.digest, "frozen_at": frozen_at,
                      "scope": spec["scope"], "threshold": selected.threshold,
                      "qualification_markets": sorted(selected.qualification_markets), "status": selected.status,
                      "qualified_through": selected.qualified_through, "qualification_sha256": a.calibration_sha256}
            blob = _json_bytes(frozen)
            if len(blob) > MAX_ARTIFACT_BYTES:
                raise ValueError("qualification artifact exceeds size bound")
            _new_file(a.artifact, blob)
            report = {"status": "FROZEN_RESEARCH_ONLY", "sha256": hashlib.sha256(blob).hexdigest(),
                      "qualification": counts, "eligibility": selected.status}
        else:
            if not a.prospective or not a.prospective_sha256 or now < plan.spans["prospective"][1]:
                raise ValueError("prospective warning outcomes remain sealed")
            frozen = json.loads(_pinned(a.artifact, a.artifact_sha256, MAX_ARTIFACT_BYTES))
            if (frozen.get("schema") != SCHEMA or frozen.get("registry_sha256") != plan.digest
                    or frozen.get("scope") != spec["scope"] or not _num(frozen.get("frozen_at"))
                    or not plan.spans["calibration"][1] <= frozen["frozen_at"] < plan.spans["prospective"][0]
                    or frozen.get("qualified_through", 0) > frozen["frozen_at"]):
                raise ValueError("warning artifact has the wrong provenance")
            selected = Gate(scope, frozen["threshold"], frozen["qualified_through"],
                            frozenset(frozen["qualification_markets"]), frozen["status"])
            report = {"status": "PROSPECTIVE_RESEARCH_ONLY", "metrics": assess(selected, _phase(
                a.prospective, a.prospective_sha256, plan, "prospective", scope, now))}
        print(_json_bytes(report).decode())
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
