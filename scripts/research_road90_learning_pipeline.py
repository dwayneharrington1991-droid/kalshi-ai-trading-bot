"""One portable tick of a fresh, registered, off-box ROAD TO 90 learning schedule.

Only finalized, locally deposited phase exports are discovered. The worker does not
fetch data, start schedules, notify, serve, or promote. It resumes at a signed-input
stage boundary and never opens prospective input before the registered end.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

import registry_fingerprints
from research_master_coordination import guard_cohort
from research_sledgehammer_cohort import registry, span, utc_now


ROOT = Path(__file__).resolve().parents[1]
STOP = ROOT / ".claude" / "ROAD90_STOP"
MIN_START = datetime.fromisoformat("2026-12-17T18:00:00+00:00").timestamp()
GIB = 1024 ** 3
MAX_EXPORT = GIB
MAX_INFLATED_QUOTES = 512 * 1024 ** 2
MAX_META = 1024 * 1024
MAX_OUTPUT = 32 * 1024 ** 2
MAX_SECONDS = 3600
MAX_FAILURES = 3
SHA = re.compile(r"[0-9a-f]{64}\Z")
IDENT = re.compile(r"[a-z][a-z0-9_-]{0,47}\Z")
DELAYS = (3, 5, 10, 15)
QUOTES = ("quotes/manifest.json", "quotes/kalshi.jsonl.gz")
MASTER_PACKET = ("master-phase/manifest.json", "master-phase/master.jsonl")
FLIP_GATE_PACKET = ("flip-qualification/manifest.json", "flip-qualification/warnings.jsonl")
BUNDLES = {"quotes": QUOTES, "master-phase": MASTER_PACKET, "flip-qualification": FLIP_GATE_PACKET}
TOOLS = {
    "bid": ("research_bid_intervals", True),
    "joint_bid": ("research_joint_bid", True),
    "master": ("research_master_v1_frozen", True),
    "master_phase2": ("research_road90_phase2_master_runner", True),
    "flip_qualification": ("research_road90_flip_gate_runner", True),
    "sell": ("research_road90_executable_sell", False),
    "reversal": ("research_road90_reversal_events", False),
    "engine_c": ("research_road90_engine_c", False),
    "breakthrough": ("research_road90_breakthrough", False),
}


class ResourceWait(RuntimeError):
    pass


@dataclass(frozen=True)
class Spec:
    name: str
    kind: str
    options: tuple
    inputs: tuple
    module: str
    freezes: bool


def _timestamp(value):
    when = datetime.fromisoformat(value)
    if when.utcoffset() is None:
        raise ValueError("timestamps must carry an explicit offset")
    return when.timestamp()


def _decode(raw):
    def invalid(token):
        raise ValueError(f"non-finite JSON value: {token}")

    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("duplicate JSON property")
        return obj

    result = json.loads(raw, parse_constant=invalid, object_pairs_hook=unique)
    if not isinstance(result, dict):
        raise ValueError("expected a JSON object")
    return result


def _digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _meta(path):
    if path.is_symlink():
        raise ValueError("linked metadata refused")
    with path.open("rb") as source:
        raw = source.read(MAX_META + 1)
    if len(raw) > MAX_META:
        raise ValueError("metadata exceeds size limit")
    return raw


def _spec(job, config):
    name, kind = job["name"], job["kind"]
    if not isinstance(name, str) or not IDENT.fullmatch(name) or kind not in TOOLS:
        raise ValueError("unknown experiment or invalid identifier")
    module, freezes = TOOLS[kind]
    allowed = {"name", "kind"}
    options = []
    inputs = ["quotes"]
    if kind == "master":
        from research_master_v1 import HEADS

        allowed.add("head")
        if job["head"] not in HEADS:
            raise ValueError("unknown registered MASTER head")
        options = ["--head", job["head"]]
        inputs = ["master.json"]
    elif kind == "master_phase2":
        inputs = ["master-phase"]
    elif kind == "flip_qualification":
        inputs = ["flip-qualification"]
    elif kind in ("bid", "joint_bid", "sell", "breakthrough"):
        allowed.add("delay")
        if type(job["delay"]) is not int or job["delay"] not in DELAYS:
            raise ValueError("unregistered reaction delay")
        options = ["--delay", str(job["delay"])]
    if kind == "engine_c":
        inputs += ["depth.sqlite3"]
    if kind == "breakthrough":
        breakthrough = config["road90_breakthrough"]
        if breakthrough["engine_versions"]:
            inputs += ["engines.json"]
        if breakthrough["include_flow"]:
            inputs += ["flow.json", "flow-receipt.json"]
    if set(job) != allowed:
        raise ValueError("unknown or missing experiment options")
    return Spec(name, kind, tuple(options), tuple(inputs), module, freezes)


def _plan(path, digest):
    if not SHA.fullmatch(digest):
        raise ValueError("an exact registry SHA-256 is required")
    raw = _meta(path)
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("registry hash mismatch")
    data = _decode(raw)
    for bounds in (*data["windows"].values(), *data["protected_windows"].values()):
        tuple(_timestamp(value) for value in bounds)
    _timestamp(data["registered_at"])
    plan = registry(path, digest)
    guard_cohort(plan)
    if any(lo < MIN_START for lo, _ in plan.spans.values()):
        raise ValueError("plan precedes the conservative ROAD TO 90 boundary")
    commit = data.get("code_commit")
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("phase export checkout identity is missing")
    spec = data["road90_learning"]
    if set(spec) != {"schema", "jobs"} or spec["schema"] != "road90-learning.v1":
        raise ValueError("unsupported learning schedule")
    jobs = tuple(_spec(job, data) for job in spec["jobs"])
    if not jobs or len(jobs) > 24 or len({job.name for job in jobs}) != len(jobs):
        raise ValueError("schedule requires 1–24 distinctly named jobs")
    source = data["dependency_fingerprints"]
    required = {Path(__file__).stem, *(job.module for job in jobs)}
    if not required <= set(source["entries"]):
        raise ValueError("runner and all selected experiment modules must be pinned")
    try:
        registry_fingerprints.verify(data)
    except SystemExit as exc:
        raise ValueError("registrations or source fingerprints do not match") from exc
    return plan, data, jobs, raw


def _available_memory():
    if os.name != "nt":
        from research_registered_runner import available_memory

        return available_memory()
    import ctypes
    from ctypes import wintypes

    class Memory(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD)] + [
            (field, ctypes.c_uint64)
            for field in ("total", "available", "page", "page_free", "virtual", "virtual_free", "extended")
        ]

    mem = Memory()
    mem.length = ctypes.sizeof(mem)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
        raise ResourceWait("Windows memory could not be verified")
    return mem.available


def _off_box():
    if os.environ.get("SLEDGEHAMMER_OFFBOX_WORKER") != "1" or Path("/home/opc/dual-ai-alerts").exists():
        raise ValueError("explicit off-box worker acknowledgement is required")


def _preflight(state, job):
    floor = (4 if job.kind == "engine_c" else 2) * GIB
    try:
        enough_memory = _available_memory() >= floor
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ResourceWait("usable memory could not be verified") from exc
    if not enough_memory or shutil.disk_usage(state).free < 3 * GIB:
        raise ResourceWait("off-box disk or memory floor is unavailable")


@contextmanager
def _lock(state):
    path = state / ".worker.lock"
    if path.is_symlink():
        raise ValueError("linked worker lock refused")
    with path.open("a+b") as file:
        try:
            if os.name == "nt":
                import msvcrt

                if not file.tell():
                    file.write(b"\0")
                    file.flush()
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
        else:
            yield True
        # Closing the handle releases the kernel lock, including when a tick fails.


def _local_file(root, relative):
    path = root / relative
    if path.is_symlink() or path.resolve(strict=True) != path:
        raise ValueError("phase input must be a local unlinked file")
    if not path.is_file():
        raise ValueError("phase input is not a regular file")
    return path


def _copy(source, target, expected):
    count, digest = 0, hashlib.sha256()
    target.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as src, target.open("xb") as dst:
        while chunk := src.read(1024 * 1024):
            count += len(chunk)
            if count > expected["bytes"]:
                raise ValueError("phase payload grew during snapshot")
            digest.update(chunk)
            dst.write(chunk)
    if count != expected["bytes"] or digest.hexdigest() != expected["sha256"]:
        raise ValueError("phase payload checksum or length mismatch")


def _bounded_quotes(path):
    total = 0
    with gzip.open(path, "rb") as source:
        while chunk := source.read(1024 * 1024):
            total += len(chunk)
            if total > MAX_INFLATED_QUOTES:
                raise ValueError("quote payload exceeds uncompressed worker budget")


def _snapshot(inbox, scratch, phase, job, plan, config):
    source = inbox / phase
    raw = _meta(_local_file(source, "phase_manifest.json"))
    pin = hashlib.sha256(raw).hexdigest()
    marker = _meta(_local_file(source, "DONE")).decode("ascii").strip()
    if marker != pin:
        raise ValueError("phase is not finalized for this manifest")
    manifest = _decode(raw)
    bounds = (manifest["since"], manifest["until_exclusive"])
    for value in bounds:
        _timestamp(value)
    if (manifest["schema"] != "sledgehammer-phase-export.v1" or manifest["registry_sha256"] != plan.digest
            or manifest["phase"] != phase or manifest["code_commit"] != config["code_commit"]
            or span(bounds, market_aligned=True) != plan.spans[phase]):
        raise ValueError("phase export registry, clock or identity mismatch")
    names = {child for key in job.inputs for child in BUNDLES.get(key, (key,))}
    files = manifest["files"]
    if not names <= files.keys():
        raise FileNotFoundError("registered experiment input is not deposited")
    total = 0
    for name in sorted(names):
        member = files[name]
        size = member["bytes"]
        if type(size) is not int or not 0 < size <= MAX_EXPORT or not SHA.fullmatch(member["sha256"]):
            raise ValueError("phase member does not have bounded byte evidence")
        total += size
        if total > MAX_EXPORT:
            raise ValueError("phase exceeds worker input budget")
        if name.endswith(".json") and size > MAX_OUTPUT:
            raise ValueError("phase sidecar exceeds size budget")
        _copy(_local_file(source, name), scratch / name, member)
    if "quotes" in job.inputs:
        quote_manifest = _decode(_meta(scratch / QUOTES[0]))
        if (quote_manifest.get("registry_sha256") != plan.digest or quote_manifest.get("phase") != phase
                or [quote_manifest.get("since"), quote_manifest.get("until_exclusive")] != list(bounds)
                or quote_manifest["files"]["kalshi.jsonl.gz"] != files[QUOTES[1]]):
            raise ValueError("quote manifest not bound to the exact phase archive")
        _bounded_quotes(scratch / QUOTES[1])
    args = {}
    for key in job.inputs:
        p = scratch / key
        rel = BUNDLES.get(key, (key,))[0]
        args[key] = (p, files[rel]["sha256"])
    return args, {"phase_manifest_sha256": pin, "members": {name: files[name]["sha256"] for name in sorted(names)}}


def _command(job, stage, registry_path, digest, inputs, artifact_path, artifact_sha):
    command = [sys.executable, "-s", str(ROOT / "scripts" / f"{job.module}.py")]
    if job.freezes:
        mode = "fit" if job.kind == "master_phase2" and stage == "freeze" else stage
        command += [mode, "--artifact", str(artifact_path)]
    command += ["--registry", str(registry_path), "--registry-sha256", digest]
    if stage == "evaluate":
        command += ["--artifact-sha256", artifact_sha]
    if not (stage == "evaluate" and job.kind in ("bid", "joint_bid")):
        command.extend(job.options)
    for phase, package in inputs.items():
        for key, (path, sha) in package.items():
            arg = phase
            if job.kind in ("engine_c", "breakthrough"):
                arg += "-" + key.removesuffix(".sqlite3").removesuffix(".json")
            command += [f"--{arg}", str(path), f"--{arg}-sha256", sha]
    return command


def _child(command, limit, temp):
    inherited = ("PATH", "SystemRoot", "WINDIR", "HOME", "USERPROFILE", "LANG")
    env = {key: os.environ[key] for key in inherited if key in os.environ}
    env.update(
        OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1",
        PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1", SLEDGEHAMMER_OFFBOX_WORKER="1",
        TMP=str(temp), TEMP=str(temp), TMPDIR=str(temp),
    )
    end = time.monotonic() + limit
    with tempfile.TemporaryFile(dir=temp) as stdout, tempfile.TemporaryFile(dir=temp) as stderr:
        process = subprocess.Popen(command, env=env, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr)
        try:
            while process.poll() is None:
                if STOP.exists() or time.monotonic() >= end:
                    raise RuntimeError("worker deadline or emergency stop reached")
                if any(os.fstat(f.fileno()).st_size > MAX_OUTPUT for f in (stdout, stderr)):
                    raise RuntimeError("worker exceeded output budget")
                time.sleep(.05)
            if process.returncode:
                raise RuntimeError(f"registered worker exited {process.returncode}")
            stdout.seek(0)
            raw = stdout.read(MAX_OUTPUT + 1)
            if len(raw) > MAX_OUTPUT:
                raise ValueError("worker report exceeds output budget")
            return _decode(raw)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)


def _write(path, record):
    with path.open("xb") as file:
        file.write((json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode())
        file.flush()
        os.fsync(file.fileno())


def _stage_evidence(path, expected, lo, hi):
    if path.is_symlink():
        raise ValueError("linked checkpoint refused")
    if not path.exists():
        return None
    receipt = _decode(_meta(_local_file(path, "receipt.json")))
    if any(receipt.get(key) != value for key, value in expected.items()):
        raise ValueError("checkpoint belongs to a different registration or stage")
    if not lo <= receipt["started_at"] <= receipt["completed_at"] < hi:
        raise ValueError("checkpoint timestamp is outside the authorized stage")
    need = {"report.json", "artifact.json"} if expected["stage"] == "freeze" else {"report.json"}
    if set(receipt["files"]) != need:
        raise ValueError("checkpoint has incomplete file evidence")
    for name, sha in receipt["files"].items():
        file = _local_file(path, name)
        if file.stat().st_size > MAX_OUTPUT or _digest(file) != sha:
            raise ValueError("checkpoint output checksum mismatch")
    return receipt


def _sync_directory(path):
    if os.name != "nt":
        file = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(file)
        finally:
            os.close(file)


def _publish(stage, output, expected, job, phases, plan, config, registry_bytes, frozen, inbox, now):
    with tempfile.TemporaryDirectory(prefix=f".{job.name}-", dir=output.parent) as tmp:
        temp = Path(tmp)
        staging = temp / "committed"
        staging.mkdir(mode=0o700)
        artifact_path = staging / "artifact.json"
        registry_path = temp / "registered.json"
        registry_path.write_bytes(registry_bytes)
        inputs, evidence = {}, {}
        prospective_start, prospective_end = plan.spans["prospective"]
        ready = max(plan.frozen, plan.spans["calibration"][1])
        for phase in phases:
            legal = now() >= prospective_end if phase == "prospective" else ready <= now() < prospective_start
            if STOP.exists() or not legal:
                raise RuntimeError("phase is sealed or the development window expired")
            inputs[phase], evidence[phase] = _snapshot(inbox, temp / phase, phase, job, plan, config)
        artifact_sha = None
        if frozen:
            live_path, receipt = frozen
            artifact_sha = receipt["files"]["artifact.json"]
            artifact_path = temp / "immutable-artifact.json"
            stored = _local_file(live_path, "artifact.json")
            _copy(stored, artifact_path, {"bytes": stored.stat().st_size, "sha256": artifact_sha})
        command = _command(job, stage, registry_path, plan.digest, inputs, artifact_path, artifact_sha)
        start = now()
        limit = MAX_SECONDS if stage == "evaluate" else min(MAX_SECONDS, plan.spans["prospective"][0] - start)
        if STOP.exists() or limit <= 0 or (stage == "evaluate" and start < prospective_end):
            raise RuntimeError("stage window expired before execution")
        report = _child(command, limit, temp)
        stop = now()
        if stage != "evaluate" and stop >= plan.spans["prospective"][0]:
            raise RuntimeError("training completed after the freeze window")
        if STOP.exists() or not math.isfinite(stop) or stop < start:
            raise RuntimeError("research publication stopped")
        checksums = {}
        if stage == "freeze":
            status = "FROZEN_RESEARCH_ONLY" if job.kind in ("master_phase2", "flip_qualification") else "SHADOW_FROZEN"
            artifact = _local_file(staging, "artifact.json")
            if artifact.stat().st_size > MAX_OUTPUT:
                raise ValueError("frozen artifact exceeds output budget")
            if report.get("status") != status or _digest(artifact) != report.get("sha256"):
                raise ValueError("registered worker did not provide a matching frozen artifact")
            checksums["artifact.json"] = report["sha256"]
            with artifact.open("rb+") as file:
                os.fsync(file.fileno())
        elif stage == "evaluate":
            status = "PROSPECTIVE_RESEARCH_ONLY" if job.kind in ("master_phase2", "flip_qualification") else "PROSPECTIVE_EVALUATED"
            if report.get("status") != status:
                raise ValueError("worker did not provide a prospective report")
        elif report.get("mode") not in ("development_only", "development_assessment_only"):
            raise ValueError("worker did not provide a development-only report")
        _write(staging / "report.json", report)
        checksums["report.json"] = _digest(staging / "report.json")
        _write(staging / "receipt.json", {
            **expected, "inputs": evidence, "files": checksums,
            "frozen_artifact_sha256": artifact_sha, "started_at": start, "completed_at": stop,
        })
        _sync_directory(staging)
        staging.rename(output)
        _sync_directory(output.parent)


def _job_tick(job, plan, config, registry_bytes, state, inbox, now, can_run):
    start, end = plan.spans["prospective"]
    ready = max(plan.frozen, plan.spans["calibration"][1])
    moment = now()
    if not math.isfinite(moment):
        raise ValueError("invalid worker clock")
    if moment < ready:
        return "WAITING_FOR_CALIBRATION", False
    expected = {"registry_sha256": plan.digest, "job": job.name, "kind": job.kind}
    fit_stage = "freeze" if job.freezes else "diagnostic"
    fit_path = state / f"{job.name}.{fit_stage}"
    fit = _stage_evidence(fit_path, {**expected, "stage": fit_stage}, ready, start)
    if not fit:
        if moment >= start:
            return "MISSED_DEVELOPMENT_WINDOW", False
        phases = ("calibration",) if job.kind == "flip_qualification" else ("fit", "calibration")
        stage, output = fit_stage, fit_path
    elif not job.freezes:
        return "DIAGNOSTIC_COMPLETE", False
    elif moment < end:
        return "WAITING_FOR_PROSPECTIVE", False
    else:
        stage, output, phases = "evaluate", state / f"{job.name}.evaluate", ("prospective",)
        if _stage_evidence(output, {**expected, "stage": stage}, end, math.inf):
            return "EVALUATE_COMPLETE", False
    if not can_run:
        return "READY_NEXT_TICK", False
    # The trusted exporter writes DONE last. Do not enumerate any other phase.
    if any(not (inbox / phase / "DONE").is_file() for phase in phases):
        return "WAITING_FOR_INPUT", False
    attempts = state / f".{job.name}.{stage}.failures"
    if sum((attempts / str(i)).exists() for i in range(MAX_FAILURES)) >= MAX_FAILURES:
        return "FAILED_RETRY_LIMIT", False
    try:
        _preflight(state, job)
        _publish(stage, output, {**expected, "stage": stage}, job, phases, plan, config, registry_bytes,
                 (fit_path, fit) if fit else None, inbox, now)
    except ResourceWait:
        return "WAITING_FOR_RESOURCES", False
    except FileNotFoundError:
        return "WAITING_FOR_INPUT", False
    except (OSError, TypeError, KeyError, ValueError, RuntimeError) as exc:
        attempts.mkdir(mode=0o700, exist_ok=True)
        ordinal = next(i for i in range(MAX_FAILURES) if not (attempts / str(i)).exists())
        _write(attempts / str(ordinal), {"at": now(), "error": type(exc).__name__, "stage": stage})
        return "FAILED", True
    return stage.upper() + "_COMPLETE", True


def tick(registry_path, sha256, inbox, state, *, now=utc_now, max_jobs=1):
    _off_box()
    if STOP.exists():
        return {"status": "EMERGENCY_STOP", "jobs": {}}
    if type(max_jobs) is not int or not 1 <= max_jobs <= 4:
        raise ValueError("one tick may run 1–4 jobs")
    plan, config, jobs, raw = _plan(registry_path, sha256)
    if inbox.is_symlink() or state.is_symlink():
        raise ValueError("input and state roots must be local directories")
    inbox = inbox.resolve()
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    state = state.resolve()
    if state.is_relative_to(inbox) or inbox.is_relative_to(state):
        raise ValueError("input and output roots must be separate")
    if os.name != "nt" and state.stat().st_mode & 0o077:
        raise ValueError("worker state must be private")
    with _lock(state) as acquired:
        if not acquired:
            return {"status": "WORKER_BUSY", "jobs": {}}
        scoped_state = state / plan.digest
        scoped_state.mkdir(mode=0o700, exist_ok=True)
        if scoped_state.is_symlink():
            raise ValueError("linked worker stage state refused")
        events = {}
        runs = 0
        for job in jobs:
            if STOP.exists():
                return {"status": "EMERGENCY_STOP", "jobs": events}
            try:
                events[job.name], used = _job_tick(job, plan, config, raw, scoped_state, inbox, now, runs < max_jobs)
                runs += used
            except (OSError, TypeError, KeyError, ValueError):
                events[job.name] = "CHECKPOINT_REJECTED"
    return {"status": "TICK_COMPLETE", "registry_sha256": plan.digest, "jobs": events}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=Path, required=True)
    parser.add_argument("--registry-sha256", required=True)
    parser.add_argument("--inbox", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--max-jobs", type=int, choices=range(1, 5), default=1)
    args = parser.parse_args()
    try:
        report = tick(args.registry, args.registry_sha256, args.inbox, args.state, max_jobs=args.max_jobs)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
