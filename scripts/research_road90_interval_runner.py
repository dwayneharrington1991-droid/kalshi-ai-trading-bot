"""Freeze price uncertainty on calibration markets, then score a sealed later cohort."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path

import research_road90_interval_calibration as ic
from registry_fingerprints import closure
from research_engine_c_streamed import preflight
from research_master_coordination import guard_cohort
from research_road90_phase2_master_runner import (
    EARLIEST, MAX_ARTIFACT_BYTES, MAX_MANIFEST_BYTES, MAX_PACKET_BYTES, _json_bytes, _new_file, _num, _pinned,
)
from research_sledgehammer_cohort import registry, utc_now

SCHEMA = "road90-price-interval-90233/1"


def protocol_sha256():
    return sha256(_json_bytes(closure((Path(__file__).stem,)))).hexdigest()


def _packet(folder, pin, plan, phase, scope, now):
    start, end = plan.spans[phase]
    if now < end:
        raise ValueError("interval outcomes are still sealed")
    m = json.loads(_pinned(folder / "manifest.json", pin, MAX_MANIFEST_BYTES))
    if (m.get("schema") != SCHEMA or m.get("registry_sha256") != plan.digest
            or m.get("scope") != asdict(scope) or m.get("phase") != phase):
        raise ValueError("packet scope or chronology is unverified")
    blob = _pinned(folder / "intervals.jsonl", m.get("rows_sha256"), MAX_PACKET_BYTES)
    lines = blob.splitlines()
    if not 0 < len(lines) <= 50_000 or len(lines) != m.get("rows"):
        raise ValueError("invalid interval packet size")
    rows = [ic.Row(**json.loads(line)) for line in lines]
    if any(not _num(row.opening) or not start <= row.opening or row.opening + 900 > end for row in rows):
        raise ValueError("interval row is outside the registered market phase")
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("freeze", "evaluate"))
    for k in ("registry", "packet", "artifact"):
        p.add_argument("--" + k, required=True, type=Path)
    for k in ("registry", "packet", "artifact"):
        p.add_argument("--" + k + "-sha256", required=(k != "artifact"))
    a = p.parse_args()
    try:
        preflight()
        plan = registry(a.registry, a.registry_sha256)
        guard_cohort(plan)
        spec = json.loads(_pinned(a.registry, plan.digest, MAX_MANIFEST_BYTES))["price_interval_90233"]
        if (any(lo < EARLIEST for lo, _ in plan.spans.values()) or spec["protocol_sha256"] != protocol_sha256()
                or not _num(spec["model_frozen_at"]) or spec["model_frozen_at"] >= plan.spans["calibration"][0]
                or plan.frozen >= plan.spans["calibration"][0]):
            raise ValueError("interval model was not registered before the calibration markets")
        scope = ic.Scope(**spec["scope"])
        scope.validate()
        now = utc_now()
        if a.mode == "freeze":
            if not plan.spans["calibration"][1] <= now < plan.spans["prospective"][0]:
                raise ValueError("only a released calibration cohort in the freeze window is allowed")
            model = ic.calibrate(_packet(a.packet, a.packet_sha256, plan, "calibration", scope, now), scope)
            frozen = utc_now()
            if not now <= frozen < plan.spans["prospective"][0]:
                raise ValueError("interval calibration finished after the freeze deadline")
            data = {**asdict(model), "calibrated_markets": sorted(model.calibrated_markets)}
            content = _json_bytes({"schema": SCHEMA, "registry_sha256": plan.digest, "frozen_at": frozen, "data": data})
            if len(content) > MAX_ARTIFACT_BYTES:
                raise ValueError("frozen interval artifact exceeds budget")
            _new_file(a.artifact, content)
            result = {"status": "FROZEN_RESEARCH_ONLY", "sha256": sha256(content).hexdigest(),
                      "resolved_markets": model.resolved_markets}
        else:
            if now < plan.spans["prospective"][1]:
                raise ValueError("prospective interval outcomes remain sealed")
            bound = json.loads(_pinned(a.artifact, a.artifact_sha256, MAX_ARTIFACT_BYTES))
            data = bound["data"]
            if (bound.get("schema") != SCHEMA or bound.get("registry_sha256") != plan.digest
                    or data.get("scope") != spec["scope"] or not _num(bound.get("frozen_at"))
                    or not plan.spans["calibration"][1] <= bound["frozen_at"] < plan.spans["prospective"][0]
                    or not _num(data.get("ready_at")) or data["ready_at"] > bound["frozen_at"]
                    or not _num(data.get("correction")) or not 0 <= data["correction"] <= 1
                    or any(not _num(value) or not 0 <= value <= 1 for _, value in data["regime_corrections"])):
                raise ValueError("interval artifact scope or chronology is unverified")
            model = ic.Frozen(scope, data["correction"], tuple(tuple(k) for k in data["regime_corrections"]),
                              frozenset(data["calibrated_markets"]), data["ready_at"], data["resolved_markets"])
            result = {"status": "PROSPECTIVE_RESEARCH_ONLY", "metrics": ic.assess(
                model, _packet(a.packet, a.packet_sha256, plan, "prospective", scope, now))}
        print(_json_bytes(result).decode())
    except (OSError, KeyError, TypeError, ValueError) as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
