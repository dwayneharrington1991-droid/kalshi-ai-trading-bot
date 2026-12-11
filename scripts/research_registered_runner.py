"""One resumable tick of an unattended, off-box registered research schedule."""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from research_sledgehammer_cohort import pinned_json, registry, utc_now

TOOLS = {
    "bid": ("research_bid_intervals.py", True),
    "joint_bid": ("research_joint_bid.py", True),
    "master": ("research_master_v1_frozen.py", True),
    "engine_c": ("research_engine_c_executable.py", False),
    "joint_temporal": ("research_joint_temporal.py", True),
    "liquidity_tail": ("research_liquidity_tail.py", False),
}
IDENTIFIER = re.compile(r"[a-z][a-z0-9_-]{0,47}\Z")
DELAYS = (3, 5, 10, 15)
GIB = 1024 ** 3


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def available_memory():
    info = Path("/proc/meminfo").read_text()
    available = int(re.search(r"^MemAvailable:\s+(\d+) kB", info, re.M)[1]) * 1024
    controller = Path("/sys/fs/cgroup")
    memberships = Path("/proc/self/cgroup").read_text().splitlines()
    membership = next((line.partition("::")[2] for line in memberships if line.startswith("0::")), None)
    if membership is None:
        raise ValueError("worker memory limit cannot be verified without cgroups v2")
    path = controller / membership.lstrip("/")
    while path.is_relative_to(controller):
        limit, current = path / "memory.max", path / "memory.current"
        if limit.is_file() and current.is_file():
            ceiling = limit.read_text().strip()
            if ceiling != "max":
                available = min(available, max(0, int(ceiling) - int(current.read_text())))
        path = path.parent
    return available


def preflight(output, minimum_memory):
    # The runner requires a dedicated off-box worker and a local acknowledgement.
    # A live Oracle checkout or state directory may not be used as the worker.
    if os.environ.get("SLEDGEHAMMER_OFFBOX_WORKER") != "1" or Path("/home/opc/dual-ai-alerts").exists():
        raise ValueError("run only on the acknowledged off-box research worker")
    if shutil.disk_usage(output).free < 2 * GIB or available_memory() < minimum_memory:
        raise ValueError("worker resource floor not met")
    if hasattr(os, "getloadavg") and os.getloadavg()[0] >= len(os.sched_getaffinity(0)) * 2:
        raise ValueError("worker CPU is saturated")


@contextmanager
def locked(output):
    with (output / ".runner.lock").open("a", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def checked_input(spec, registry_sha, phase):
    if set(spec) == {"receipt"}:
        path = Path(spec["receipt"])
        if path.is_symlink():
            raise ValueError("input receipt must be a local private file")
        stat = path.stat()
        if stat.st_uid != os.getuid() or stat.st_mode & 0o077:
            raise ValueError("input receipt must be owned by the worker and private")
        spec = json.loads(path.read_text())
        if spec["phase"] != phase or spec["registry_sha256"] != registry_sha:
            raise ValueError("input receipt cohort mismatch")
    p = Path(spec["path"])
    hashed = p / "manifest.json" if p.is_dir() else p
    if not hashed.is_file():
        raise FileNotFoundError(hashed.name)
    if digest(hashed) != spec["sha256"]:
        raise ValueError("input checksum mismatch")
    return p, spec["sha256"]


def validate_job(job):
    name, kind = job["name"], job["kind"]
    if not IDENTIFIER.fullmatch(name) or kind not in TOOLS:
        raise ValueError("unsupported job")
    expected = {"name", "kind"}
    if kind == "liquidity_tail":
        expected.add("prospective")
    else:
        expected.update(("fit", "calibration"))
    if TOOLS[kind][1]:
        expected.add("prospective")
    if kind == "joint_temporal":
        expected.add("architecture")
        if job["architecture"] not in ("gru", "tcn"):
            raise ValueError("invalid temporal architecture")
    if kind in ("bid", "joint_bid", "joint_temporal"):
        expected.add("delay")
        if type(job["delay"]) is not int or job["delay"] not in DELAYS:
            raise ValueError("invalid reaction delay")
    if kind == "master":
        expected.add("head")
        if not IDENTIFIER.fullmatch(job["head"]):
            raise ValueError("invalid MASTER head")
    if set(job) != expected:
        raise ValueError("unknown or missing job fields")


def completion(directory, expected):
    if not directory.exists():
        return None
    try:
        receipt = json.loads((directory / "receipt.json").read_text())
    except FileNotFoundError as exc:
        raise ValueError("missing checkpoint receipt") from exc
    if any(receipt.get(key) != value for key, value in expected.items()):
        raise ValueError("existing checkpoint belongs to another schedule")
    required = {"artifact.json", "report.json"} if expected["stage"] == "freeze" else {"report.json"}
    if set(receipt["checksums"]) != required:
        raise ValueError("incomplete checkpoint checksum set")
    for name, sha in receipt["checksums"].items():
        if not (directory / name).is_file() or digest(directory / name) != sha:
            raise ValueError("checkpoint checksum mismatch")
    return receipt


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def execute(job, stage, plan, checkout, output, expected, inputs, artifact=None, *, deadline=None, now=utc_now):
    tool, freezes = TOOLS[job["kind"]]
    with tempfile.TemporaryDirectory(prefix=".research-", dir=output.parent) as temp:
        staging = Path(temp) / "complete"
        staging.mkdir(mode=0o700)
        dst_artifact = staging / "artifact.json"
        command = [sys.executable, str(checkout / "scripts" / tool)]
        if freezes:
            command += [stage, "--artifact", str(dst_artifact if stage == "freeze" else artifact[0])]
            if stage == "evaluate":
                command += ["--artifact-sha256", artifact[1]]
            if "delay" in job and (stage == "freeze" or job["kind"] == "joint_temporal"):
                command += ["--delay", str(job["delay"])]
            if job["kind"] == "joint_temporal":
                command += ["--architecture", job["architecture"]]
        command += ["--registry", str(plan["registry"]), "--registry-sha256", plan["registry_sha256"]]
        if "head" in job:
            command += ["--head", job["head"]]
        for name, (path, sha) in inputs.items():
            command += [f"--{name}", str(path), f"--{name}-sha256", sha]
        # These scripts have no network or account calls. Pass only runtime paths
        # and thread limits rather than inheriting ambient credentials.
        env = {name: os.environ[name] for name in ("PATH", "HOME", "LANG") if name in os.environ}
        env.update(OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1", PYTHONNOUSERSITE="1")
        env["SLEDGEHAMMER_OFFBOX_WORKER"] = "1"  # tick verified off-box and resource preflight
        timeout = min(3600, deadline - now()) if deadline is not None else 3600
        if timeout <= 0:
            raise ValueError("freeze deadline passed before training")
        result = subprocess.run(command, env=env, cwd=checkout, capture_output=True, text=True, timeout=timeout, check=False)
        if result.returncode:
            raise RuntimeError(f"research worker failed ({result.returncode}): {result.stderr[-1500:].strip()}")
        report = json.loads(result.stdout)
        good = {"freeze": "SHADOW_FROZEN", "evaluate": "PROSPECTIVE_EVALUATED",
                "diagnostic": "DEVELOPMENT_CALIBRATION_DIAGNOSTIC"}
        if report.get("status") != good[stage]:
            raise ValueError("unexpected worker result")
        published = staging / "report.json"
        published.write_text(json.dumps(report, sort_keys=True, allow_nan=False) + "\n")
        checksums = {"report.json": digest(published)}
        if stage == "freeze":
            sha = digest(dst_artifact)
            if sha != report.get("sha256"):
                raise ValueError("frozen artifact does not match worker receipt")
            checksums["artifact.json"] = sha
        (staging / "receipt.json").write_text(json.dumps(
            {**expected, "checksums": checksums, "input_sha256": {name: sha for name, (_, sha) in inputs.items()}},
            sort_keys=True
        ) + "\n")
        for path in staging.iterdir():
            with path.open("rb") as written:
                os.fsync(written.fileno())
        sync_dir(staging)
        if deadline is not None and now() >= deadline:
            raise ValueError("freeze deadline passed before durable publication")
        staging.rename(output)
        sync_dir(output.parent)


def verify_checkout(schedule, declaration):
    checkout = Path(schedule["checkout"]).resolve(strict=True)
    code_sha = declaration["code_commit"]
    if not re.fullmatch(r"[0-9a-f]{40}", code_sha):
        raise ValueError("registry must pin an exact checkout")
    for args, expected in ((["rev-parse", "HEAD"], code_sha),
                           (["status", "--porcelain", "--untracked-files=normal"], "")):
        if subprocess.check_output(["git", *args], cwd=checkout, text=True, timeout=15).strip() != expected:
            raise ValueError("registered source checkout has changed")
    result = subprocess.run([sys.executable, str(checkout / "scripts" / "registry_fingerprints.py"), "verify",
                             "--registry", schedule["registry"], "--registry-sha256", schedule["registry_sha256"]],
                            cwd=checkout, capture_output=True, text=True, timeout=60, check=False)
    if result.returncode:
        raise ValueError(f"registry verification failed: {result.stderr[-1000:].strip()}")
    policy = checkout / "scripts" / "telegram_policy.py"
    table = checkout / "research_artifacts" / "hznp" / "target_table_v1.json"
    target_code = (checkout / "scripts" / "scalp_targets.py").read_text()
    table_pin = re.search(r'^TABLE_SHA = "([0-9a-f]{64})"$', target_code, re.M)
    if table_pin is None or digest(table) != table_pin[1]:
        raise ValueError("registered target table bytes mismatch")
    if declaration.get("telegram_policy_dependency_sha256", digest(policy)) != digest(policy):
        raise ValueError("registered entry policy bytes mismatch")
    return checkout


def tick(schedule_path, schedule_sha, output, *, now=utc_now):
    schedule = pinned_json(schedule_path, schedule_sha)
    if schedule["schema"] != "sledgehammer-worker.v1":
        raise ValueError("unsupported worker schedule")
    registry_path = Path(schedule["registry"])
    plan = registry(registry_path, schedule["registry_sha256"])
    declaration = pinned_json(registry_path, plan.digest)
    if schedule["adopted_registry_sha256"] != plan.digest:
        raise ValueError("research registry needs explicit adoption")
    checkout = verify_checkout(schedule, declaration)
    start, end = plan.spans["prospective"]
    ready = max(plan.frozen, plan.spans["calibration"][1])
    jobs = schedule["jobs"]
    for job in jobs:
        validate_job(job)
    if len({j["name"] for j in jobs}) != len(jobs):
        raise ValueError("duplicate job name")
    output.mkdir(mode=0o700, exist_ok=True)
    if output.is_symlink() or output.stat().st_mode & 0o077:
        raise ValueError("worker state must be a private directory")
    events = {}
    with locked(output) as acquired:
        if not acquired:
            return {"status": "WORKER_BUSY"}
        for job in jobs:
            name, kind = job["name"], job["kind"]
            expected = {"schedule_sha256": schedule_sha, "registry_sha256": plan.digest, "job": name}
            purpose = "freeze" if TOOLS[kind][1] else "diagnostic"
            developed = output / f"{name}.{purpose}"
            try:
                if kind == "liquidity_tail":
                    evaluated = output / f"{name}.evaluate"
                    proof = {**expected, "stage": "evaluate"}
                    if now() < end:
                        events[name] = "WAITING_FOR_PROSPECTIVE"
                    else:
                        if completion(evaluated, proof) is None:
                            preflight(output, GIB)
                            inputs = {"prospective": checked_input(job["prospective"], plan.digest, "prospective")}
                            execute(job, "evaluate", schedule, checkout, evaluated, proof, inputs)
                        events[name] = "EVALUATE_COMPLETE"
                    continue
                frozen = completion(developed, {**expected, "stage": purpose})
                moment = now()
                if not ready <= moment:
                    events[name] = "WAITING_FOR_CALIBRATION"
                elif frozen is None:
                    if moment >= start:
                        events[name] = "MISSED_FREEZE_WINDOW"
                        continue
                    preflight(output, {"engine_c": 4 * GIB, "joint_temporal": 2 * GIB}.get(kind, GIB))
                    inputs = {k: checked_input(job[k], plan.digest, k) for k in ("fit", "calibration")}
                    execute(job, purpose, schedule, checkout, developed, {**expected, "stage": purpose}, inputs,
                            deadline=start, now=now)
                    events[name] = purpose.upper() + "_COMPLETE"
                elif moment < end or purpose == "diagnostic":
                    events[name] = "WAITING_FOR_PROSPECTIVE" if purpose == "freeze" else "DIAGNOSTIC_COMPLETE"
                else:
                    evaluated = output / f"{name}.evaluate"
                    if completion(evaluated, {**expected, "stage": "evaluate"}) is None:
                        preflight(output, 2 * GIB if kind == "joint_temporal" else GIB)
                        inputs = {"prospective": checked_input(job["prospective"], plan.digest, "prospective")}
                        artifact = (developed / "artifact.json", frozen["checksums"]["artifact.json"])
                        execute(job, "evaluate", schedule, checkout, evaluated, {**expected, "stage": "evaluate"}, inputs, artifact)
                    events[name] = "EVALUATE_COMPLETE"
            except FileNotFoundError:
                events[name] = "WAITING_FOR_INPUT"
            except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired) as exc:
                events[name] = "FAILED"
                with (output / "failures.jsonl").open("a", encoding="utf-8") as log:
                    log.write(json.dumps({"job": name, "time": now(), "error": str(exc)}) + "\n")
    return {"status": "TICK_COMPLETE", "jobs": events}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--schedule", type=Path, required=True)
    ap.add_argument("--schedule-sha256", required=True)
    ap.add_argument("--state", type=Path, required=True)
    args = ap.parse_args()
    try:
        print(json.dumps(tick(args.schedule, args.schedule_sha256, args.state)))
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
