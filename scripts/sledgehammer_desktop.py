"""SLEDGEHAMMER desktop pipeline (Windows Task Scheduler, every 15 min; independent of any AI chat session).

Each `tick`:
  1. Pulls every registered phase export that Oracle marked DONE (scp), verifies every file against the phase
     manifest and the DONE digest, and keeps it under DATA/<phase>/ (never re-pulled once verified).
  2. In the registered freeze window (calibration end .. prospective start) runs, sequentially and once each, with
     disk/memory preflight: bid-interval freezes and joint-bid freezes at reaction delays 3/5/10/15 s, and the Engine C
     executable comparison (examples per venue at delay 5 s / horizon 120 s, then all encoders vs baselines). Every job
     runs from a fingerprint-verified checkout of the registry's code commit. A job not finished before the
     prospective opening is recorded as MISSED (its model is void for this cohort) - never frozen late.
  3. After the prospective phase is pulled: evaluates every frozen artifact plus the fixed exit-confirmation
     comparison, and writes results/summary.json.
  4. Pushes a small status (disk, memory, job states, errors, new messages) to Oracle, whose ops timer turns new
     messages and problems into Telegram notices. No orders, no account data, no Oracle training.
"""
from contextlib import contextmanager
import hashlib
import io
import json
import os
import shutil
import shlex
import tempfile
import subprocess
import sys
import tarfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]                  # C:\Users\dj_he\kalshi-bot-dev
REPO = ROOT / "repo"
DATA = Path(os.environ.get("SLEDGEHAMMER_DATA", ROOT / "research_r3"))
PY = ROOT / "venv" / "Scripts" / "python.exe"
# Engine C (research_engine_c.train_eval) imports torch, which the main venv lacks; research-venv-d has torch 2.15 CPU
# with the same numpy 2.5.5 / scikit-learn 1.9.1. Interpreter choice only; the registered code and inputs are unchanged.
PY_TORCH = Path(os.environ.get("SLEDGEHAMMER_TORCH_PY", ROOT / "research-venv-d" / "Scripts" / "python.exe"))


def interpreter(name):
    return PY_TORCH if name.startswith("enginec-compare-") else PY
GIT_BIN = Path(r"C:\Program Files\Git\usr\bin")
KEY = Path.home() / ".ssh" / "oracle-codespace-deploy"
HOST = "opc@129.146.120.195"
REMOTE = os.environ.get("SLEDGEHAMMER_REMOTE", "/home/opc/dual-ai-alerts/research_exports/r3")
REGISTRY_SHA = os.environ.get("SLEDGEHAMMER_REGISTRY_SHA", "63e32d7379bb0cf06b84f7f4bbba5b7c114e656d98995b073211ee7668ef47eb")
REGISTRY_FILE = Path(os.environ.get("SLEDGEHAMMER_REGISTRY_FILE", REPO / "research_artifacts" / "cohorts" / "sledgehammer-cohort-20261208-r3.json"))
DELAYS = (3, 5, 10, 15)
# A second registered study runs as its own instance (SLEDGEHAMMER_STUDY) with its own data folder, lock, registry and
# status file; "r3" is the default and is unchanged. tick() launches the MASTER v1 instance after the r3 tick.
STUDY = os.environ.get("SLEDGEHAMMER_STUDY", "r3")
MASTER_V1_FILE = Path(__file__).resolve().parents[1] / "research_artifacts" / "cohorts" / "master-v1-executable-20261214-proposal-a078c34.json"
MASTER_V1_SHA = "8ec8e06adfd3f0e2f29e8deb3a76cee7891fed91007b15f8fc9b5838abe448cb"
MASTER_V1_HEADS = ("adverse_excursion_120", "conditional_time_to_target_120", "deterioration_120", "expected_net_120",
                   "future_bid_120", "target_hit_120")
MIN_FREE_GB, MIN_MEM_GB = 3.0, 1.5
# Available-RAM floor per job family (GB). Measured 2026-12-06 on the desktop: a pinned-r3 bid/joint freeze peaks at
# 34 MB working set for a 32-market phase (r3 phases are ~112 markets -> ~0.1 GB), so 0.6 GB keeps >5x headroom while
# not letting a browser's normal footprint void the registered freeze window. Engine C comparisons keep the 4 GB gate.
JOB_MEM_GB = (("freeze-", 0.6), ("eval-", 0.6), ("mfeat-", 1.0), ("mlabel-", 1.0), ("enginec-compare-", 4.0))
# Engine C compare (pinned research_engine_c_executable, torch CPU), measured 2026-12-06 on this desktop with
# synthetic tensors of the registered shape (window 100 x 10 levels x 5 channels, float32):
#   1,500/1,250 examples: peak commit 1,357 MB (working set 1,033 MB), 204 s
#   3,000/2,500 examples: peak commit 1,486 MB (working set 1,138 MB), 437 s
# -> commit ~= 1.23 GB + 2.35 x raw tensor bytes. The floor is 1.5x that, from the ACTUAL input sizes, capped at
# the original 4 GB gate (never above it, never below 1.5 GB). Headroom 2.0x (2026-12-07): Codex measured the full
# 6,000/5,000 pinned compare on Linux at 1.44 GiB peak RSS; the Windows full-scale figure is extrapolated, so stay
# conservative (~3.5 GB at r3 scale).
ENGINE_C_BASE_GB, ENGINE_C_PER_RAW, ENGINE_C_HEADROOM = 1.23, 2.35, 2.0


def _npz_raw_bytes(path):
    """Uncompressed bytes of the arrays in an .npz, read from the .npy headers only (no array is loaded)."""
    import zipfile
    import numpy as np
    total = 0
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            with archive.open(name) as member:
                version = np.lib.format.read_magic(member)
                shape, _, dtype = (np.lib.format.read_array_header_1_0(member) if version == (1, 0)
                                   else np.lib.format.read_array_header_2_0(member))
                total += int(np.prod(shape)) * np.dtype(dtype).itemsize
    return total


def engine_c_floor_gb(argv):
    try:
        raw = sum(_npz_raw_bytes(Path(argv[argv.index(flag) + 1])) for flag in ("--fit", "--calibration"))
    except (ValueError, IndexError, OSError, KeyError):
        return 4.0                                   # inputs unreadable -> keep the original conservative gate
    need = ENGINE_C_HEADROOM * (ENGINE_C_BASE_GB + ENGINE_C_PER_RAW * raw / 1e9)
    return round(min(4.0, max(1.5, need)), 2)
MAX_PHASE_TRANSFER_BYTES = 1024 ** 3
STATE = DATA / "pipeline_state.json"
LOG = DATA / "pipeline.log"


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch(text):
    stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if stamp.utcoffset() is None:
        raise ValueError("explicit timezone required")
    return stamp.timestamp()


def log(event, **kw):
    DATA.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"at": now_iso(), "event": event, **kw}, default=str) + "\n")


def load_state():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {"jobs": {}, "messages": [], "errors": []}


def save_state(st):
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1, default=str))
    os.replace(tmp, STATE)


def message(st, text):
    st["messages"] = (st.get("messages", []) + [{"id": f"{time.time():.3f}", "text": text}])[-20:]
    log("message", text=text)


def ssh(cmd, stdin=None, timeout=120, stdout=None):
    return subprocess.run([str(GIT_BIN / "ssh.exe"), "-i", str(KEY), "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
                           "-o", "ConnectTimeout=20", HOST, cmd], input=stdin, stdout=subprocess.PIPE if stdout is None else stdout,
                          stderr=subprocess.PIPE, timeout=timeout)


def sha_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def plan():
    raw = REGISTRY_FILE.read_bytes()
    if hashlib.sha256(raw).hexdigest() != REGISTRY_SHA:
        raise RuntimeError("local registry checksum mismatch")
    return json.loads(raw)


def resources():
    free = shutil.disk_usage(DATA).free / 1e9
    mem = None
    try:
        import ctypes

        class MS(ctypes.Structure):
            _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                        ("avail", ctypes.c_ulonglong), ("tp", ctypes.c_ulonglong), ("ap", ctypes.c_ulonglong),
                        ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("ae", ctypes.c_ulonglong)]
        m = MS()
        m.l = ctypes.sizeof(MS)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            mem = m.avail / 1e9
    except Exception:                            # noqa: BLE001
        pass
    return round(free, 2), None if mem is None else round(mem, 2)


# ------------------------------------------------------------------------------------------------ pull + verify
def verify_phase(directory, phase, p):
    raw = (directory / "phase_manifest.json").read_bytes()
    marker = (directory / "DONE").read_text().split()
    if marker != [hashlib.sha256(raw).hexdigest()]:
        raise RuntimeError("DONE digest does not match the phase manifest")
    manifest = json.loads(raw)
    if (manifest["schema"] != "sledgehammer-phase-export.v1" or manifest["registry_sha256"] != REGISTRY_SHA
            or manifest["phase"] != phase or manifest["code_commit"] != p["code_commit"]
            or [manifest["since"], manifest["until_exclusive"]] != p["windows"][phase]):
        raise RuntimeError("export bound to another registered phase")
    files = manifest["files"]
    required = {"quotes/manifest.json", "quotes/kalshi.jsonl.gz"} | ({"recorder.jsonl"} if STUDY == "master_v1" else set())
    if not required <= files.keys():
        raise RuntimeError("phase export lacks quote or recorder inputs")
    for rel, info in files.items():
        path = Path(rel)
        candidate = directory / path
        if (path.is_absolute() or ".." in path.parts or not candidate.resolve().is_relative_to(directory.resolve())
                or candidate.is_symlink() or not candidate.is_file()
                or candidate.stat().st_size != info["bytes"] or sha_file(candidate) != info["sha256"]):
            raise RuntimeError(f"file mismatch: {rel}")
    return manifest


def pull(st, phase, p):
    dest = DATA / phase
    if dest.exists():
        verify_phase(dest, phase, p)
        return True
    remote_path = shlex.quote(f"{REMOTE}/{phase}")
    r = ssh(f"test -f {remote_path}/DONE && du -sb -- {remote_path}")
    if r.returncode != 0:
        return False
    expected = int(r.stdout.split()[0])
    if not 0 < expected <= MAX_PHASE_TRANSFER_BYTES:
        raise RuntimeError("registered phase exceeds transfer size budget")
    if shutil.disk_usage(DATA).free < max(MIN_FREE_GB * 1e9, 2 * expected + 300_000_000):
        raise RuntimeError("insufficient disk for transfer and extracted bundle")
    with tempfile.TemporaryDirectory(prefix=f".{phase}-", dir=DATA) as staging:
        tmp = Path(staging) / "bundle"
        tmp.mkdir()
        # Spool to local disk instead of holding the entire export in RAM.
        with tempfile.TemporaryFile(dir=DATA) as archived:
            # A bounded stream is enough to carry the allowed export plus tar
            # headers. A truncated archive will fail extraction or verification.
            r = ssh(f"cd {remote_path} && tar -cf - . | head -c {MAX_PHASE_TRANSFER_BYTES + 65536}",
                    timeout=1800, stdout=archived)
            if r.returncode or archived.tell() >= MAX_PHASE_TRANSFER_BYTES + 65536:
                raise RuntimeError(f"pull failed or exceeded size budget: {r.stderr[-200:]!r}")
            archived.seek(0)
            with tarfile.open(fileobj=archived) as tf:
                members = tf.getmembers()
                if (any(not (m.isfile() or m.isdir()) for m in members)
                        or sum(m.size for m in members) + 300_000_000 > shutil.disk_usage(DATA).free):
                    raise RuntimeError("archive has unexpected files or insufficient extraction space")
                tf.extractall(tmp, filter="data")
        manifest = verify_phase(tmp, phase, p)
        (tmp / "VERIFIED").write_text(now_iso())
        os.replace(tmp, dest)
    log("pulled", phase=phase, files=len(manifest["files"]))
    message(st, f"✅ Desktop received and verified the {phase} export ({len(manifest['files'])} files).")
    return True


@contextmanager
def scheduler_lock():
    DATA.mkdir(parents=True, exist_ok=True)
    with (DATA / ".pipeline.lock").open("a+b") as lock:
        if lock.tell() == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True


# ------------------------------------------------------------------------------------------------ jobs
def code_dir(p):
    d = DATA / "code" / p["code_commit"]
    if not (d / "scripts" / "registry_fingerprints.py").exists():
        arch = subprocess.run(["git", "-C", str(REPO), "archive", p["code_commit"], "scripts"], capture_output=True, check=True)
        tmp = DATA / "code" / (p["code_commit"] + ".tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        with tarfile.open(fileobj=io.BytesIO(arch.stdout)) as tf:
            tf.extractall(tmp, filter="data")
        for f in (tmp / "scripts").glob("*.py"):                 # canonical bytes, as on Linux/CI
            f.write_bytes(f.read_bytes().replace(b"\r\n", b"\n"))
        os.replace(tmp, d)
    r = subprocess.run([str(PY), str(d / "scripts" / "registry_fingerprints.py"), "verify", "--registry", str(REGISTRY_FILE),
                        "--registry-sha256", REGISTRY_SHA], capture_output=True, text=True, timeout=300)
    if r.returncode:
        raise RuntimeError(f"fingerprint verification failed: {(r.stdout + r.stderr)[-300:]}")
    return d


def bundle(phase):
    d = DATA / phase / "quotes"
    return d, sha_file(d / "manifest.json")


def master_v1_specs(p, stage):
    """Per head: feature packet -> executable labels joined to it -> freeze (after calibration) / evaluate (after
    prospective). Every tool is the registered code at the pinned commit; inputs are checksum-pinned by @sha:."""
    reg = ["--registry", str(REGISTRY_FILE), "--registry-sha256", REGISTRY_SHA]
    delay = str(p["master_v1"]["executable_delay_seconds"])
    art, work = DATA / "artifacts", DATA / "work"
    phases = ("fit", "calibration") if stage == "freeze" else ("prospective",)
    jobs = []
    for head in MASTER_V1_HEADS:
        for ph in phases:
            q, qs = bundle(ph)
            rec, feat, export = DATA / ph / "recorder.jsonl", work / f"feat-{ph}-{head}.json", work / f"export-{ph}-{head}.json"
            jobs.append((f"mfeat-{ph}-{head}", ["research_master_feature_packet.py", *reg, "--quotes", str(q),
                         "--quotes-sha256", qs, "--recorder", str(rec), "--recorder-sha256", "@sha:" + str(rec),
                         "--phase", ph, "--head", head, "--out", str(feat)], feat))
            jobs.append((f"mlabel-{ph}-{head}", ["research_master_executable_labels.py", *reg, "--quotes", str(q),
                         "--quotes-sha256", qs, "--phase", ph, "--delay", delay, "--features", str(feat),
                         "--features-sha256", "@sha:" + str(feat), "--head", head, "--out", str(export)], export))
        a = art / f"master-{head}.json"
        if stage == "freeze":
            jobs.append((f"freeze-master-{head}", ["research_master_v1_frozen.py", "freeze", *reg, "--head", head,
                         "--artifact", str(a), "--fit", str(work / f"export-fit-{head}.json"),
                         "--fit-sha256", "@sha:" + str(work / f"export-fit-{head}.json"),
                         "--calibration", str(work / f"export-calibration-{head}.json"),
                         "--calibration-sha256", "@sha:" + str(work / f"export-calibration-{head}.json")], a))
        else:
            ex = work / f"export-prospective-{head}.json"
            jobs.append((f"eval-master-{head}", ["research_master_v1_frozen.py", "evaluate", *reg, "--head", head,
                         "--artifact", str(a), "--artifact-sha256", "@sha:" + str(a), "--prospective", str(ex),
                         "--prospective-sha256", "@sha:" + str(ex)], DATA / "results" / f"master-{head}.json"))
    return jobs


def job_specs(p, stage):
    if STUDY == "master_v1":
        return master_v1_specs(p, stage)
    reg = ["--registry", str(REGISTRY_FILE), "--registry-sha256", REGISTRY_SHA]
    art = DATA / "artifacts"
    jobs = []
    if stage == "freeze":
        (f, fs), (c, cs) = bundle("fit"), bundle("calibration")
        for mod, tag in (("research_bid_intervals.py", "bid"), ("research_joint_bid.py", "joint")):
            for d in DELAYS:
                jobs.append((f"freeze-{tag}-d{d}", [mod, "freeze", *reg, "--artifact", str(art / f"{tag}-d{d}.json"),
                                                    "--fit", str(f), "--fit-sha256", fs, "--calibration", str(c),
                                                    "--calibration-sha256", cs, "--delay", str(d)], art / f"{tag}-d{d}.json"))
        for venue in ("coinbase", "kraken"):
            for ph in ("fit", "calibration"):
                q, qs = bundle(ph)
                depth = DATA / ph / "depth.sqlite3"
                out = art / f"enginec-{venue}-{ph}.npz"
                jobs.append((f"enginec-examples-{venue}-{ph}", ["research_engine_c_examples.py", *reg, "--phase", ph,
                             "--quotes", str(q), "--quotes-sha256", qs, "--depth", str(depth), "--depth-sha256",
                             "@sha:" + str(depth), "--venue", venue, "--delay", "5", "--horizon", "120", "--out", str(out)], out))
            fo, co = art / f"enginec-{venue}-fit.npz", art / f"enginec-{venue}-calibration.npz"
            jobs.append((f"enginec-compare-{venue}", ["research_engine_c_executable.py", *reg, "--fit", str(fo),
                         "--fit-sha256", "@sha:" + str(fo), "--calibration", str(co), "--calibration-sha256", "@sha:" + str(co)],
                         art / f"enginec-compare-{venue}.json"))
    else:
        q, qs = bundle("prospective")
        for mod, tag in (("research_bid_intervals.py", "bid"), ("research_joint_bid.py", "joint")):
            for d in DELAYS:
                a = art / f"{tag}-d{d}.json"
                jobs.append((f"eval-{tag}-d{d}", [mod, "evaluate", *reg, "--artifact", str(a), "--artifact-sha256",
                             "@sha:" + str(a), "--prospective", str(q), "--prospective-sha256", qs],
                             DATA / "results" / f"{tag}-d{d}.json"))
        jobs.append(("eval-exit-confirmation", ["research_exit_confirmation.py", str(q), "--manifest-sha256", qs, *reg],
                     DATA / "results" / "exit-confirmation.json"))
    return jobs


def receipt_path(out):
    return out.with_name(out.name + ".receipt.json")


def artifact_done(rec, out):
    if rec.get("status") != "DONE" or not out.is_file() or not receipt_path(out).is_file():
        return False
    try:
        receipt = json.loads(receipt_path(out).read_text())
        return (receipt.get("registry_sha256") == REGISTRY_SHA
                and receipt.get("artifact_sha256") == rec.get("artifact_sha256") == sha_file(out))
    except (OSError, ValueError):
        return False


def run_job(st, code, name, argv, out, deadline=None):
    rec = st["jobs"].setdefault(name, {})
    if rec.get("status") in ("MISSED", "FAILED_FINAL", "SKIPPED_NO_INPUT"):
        return
    if deadline and time.time() >= deadline and not out.is_file():
        rec.update(status="MISSED", at=now_iso())
        message(st, f"⛔ {name}: freeze deadline missed - this model is void for the cohort (no late freeze).")
        return
    args = []
    for arg in argv:
        if arg.startswith("@sha:"):
            path = Path(arg[5:])
            if not path.is_file():
                rec.update(status="WAITING_INPUT", at=now_iso(), missing=str(path))
                return
            arg = sha_file(path)
        args.append(arg)
    evidence = {"job": name, "registry_sha256": REGISTRY_SHA, "argv": args}
    if out.exists():
        try:
            receipt = json.loads(receipt_path(out).read_text())
            if (all(receipt.get(k) == value for k, value in evidence.items())
                    and receipt.get("artifact_sha256") == sha_file(out)):
                rec.update(status="DONE", at=now_iso(), out=str(out), artifact_sha256=receipt["artifact_sha256"])
                return
        except (OSError, ValueError):
            pass
        rec.update(status="FAILED_FINAL", at=now_iso(), error="output missing a matching receipt")
        message(st, f"🚨 Desktop job {name} has an unverified output; preserved for review.")
        return
    free, mem = resources()
    memory_floor = next((gb for prefix, gb in JOB_MEM_GB if name.startswith(prefix)), MIN_MEM_GB)
    if name.startswith("enginec-compare-"):
        memory_floor = engine_c_floor_gb(args)
    if free < MIN_FREE_GB or mem is None or mem < memory_floor:
        rec.update(status="WAITING_RESOURCES", at=now_iso(), free_gb=free, mem_gb=mem)
        waiting = sorted(k for k, v in st["jobs"].items() if v.get("status") == "WAITING_RESOURCES")
        if not rec.get("warned") and time.time() - st.get("resource_warned_at", 0) > 6 * 3600:
            st["resource_warned_at"] = time.time()          # one owner notice per 6 h, not one per job
            message(st, f"⚠️ Desktop resources low (disk {free} GB, memory {mem} GB available); "
                        f"waiting: {', '.join(waiting)[:300]}. Jobs resume automatically when resources free up.")
        rec["warned"] = True
        return
    out.parent.mkdir(parents=True, exist_ok=True)
    started = time.time()
    if deadline and started >= deadline:
        rec.update(status="MISSED", at=now_iso())
        return
    timeout = min(4 * 3600, deadline - started) if deadline else 4 * 3600
    try:
        with tempfile.TemporaryDirectory(prefix=f".{name}-", dir=out.parent) as folder:
            target = Path(folder) / out.name
            command = [str(interpreter(name)), str(code / "scripts" / args[0]),
                       *(str(target) if arg == str(out) else arg for arg in args[1:])]
            env = dict(os.environ, OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1")
            r = subprocess.run(command, capture_output=True, text=True, cwd=str(code / "scripts"),
                               timeout=timeout, env=env)
            (DATA / "logs").mkdir(exist_ok=True)
            (DATA / "logs" / f"{name}.log").write_text(r.stdout + "\n--- stderr ---\n" + r.stderr, encoding="utf-8")
            if r.returncode:
                raise RuntimeError(r.stderr.strip() or f"worker exited {r.returncode}")
            report = json.loads(r.stdout)
            if name.startswith("freeze-"):
                if (report.get("status") != "SHADOW_FROZEN" or not target.is_file()
                        or sha_file(target) != report.get("sha256")):
                    raise ValueError("frozen artifact missing or does not match the worker receipt")
            elif name.startswith(("mfeat-", "mlabel-")):
                schema = "master-v1-features.v1" if name.startswith("mfeat-") else "master-v1-export.v1"
                if not target.is_file() or json.loads(target.read_text(encoding="utf-8")).get("schema") != schema:
                    raise ValueError(f"{schema} packet missing or invalid")
                if name.startswith("mlabel-") and report.get("sha256") != sha_file(target):
                    raise ValueError("label export does not match the worker receipt")
            elif name.startswith("enginec-examples-"):
                if report.get("status") == "NO_ELIGIBLE_EXAMPLES":
                    rec.update(status="SKIPPED_NO_INPUT", at=now_iso())
                    return
                if report.get("status") != "EXAMPLES_WRITTEN" or not target.is_file() or not target.stat().st_size:
                    raise ValueError("Engine C examples missing or unverified")
            else:
                expected = "PROSPECTIVE_EVALUATED" if name.startswith("eval-") else "DEVELOPMENT_CALIBRATION_DIAGNOSTIC"
                if report.get("status") != expected:
                    raise ValueError("unexpected worker report status")
                target.write_text(r.stdout, encoding="utf-8")
            if deadline and time.time() >= deadline:
                rec.update(status="MISSED", at=now_iso())
                return
            sha = sha_file(target)
            receipt = target.with_name("receipt.json")
            receipt.write_text(json.dumps({**evidence, "artifact_sha256": sha}, allow_nan=False), encoding="utf-8")
            os.replace(receipt, receipt_path(out))
            os.replace(target, out)
            rec.update(status="DONE", at=now_iso(), seconds=round(time.time() - started), out=str(out), artifact_sha256=sha)
            log("job_done", job=name, seconds=rec["seconds"])
    except (RuntimeError, OSError, ValueError, AttributeError, subprocess.TimeoutExpired) as exc:
        rec["tries"] = rec.get("tries", 0) + 1
        rec.update(status="FAILED_FINAL" if rec["tries"] >= 2 else "FAILED", at=now_iso(), error=str(exc)[-400:])
        log("job_failed", job=name, error=rec["error"])
        if rec["status"] == "FAILED_FINAL":
            message(st, f"🚨 Desktop job {name} failed twice: {rec['error'][-160:]}")


def summarize(st):
    results = DATA / "results"
    results.mkdir(exist_ok=True)
    res = {}
    for name, rec in st["jobs"].items():
        if name.startswith("eval-") and rec.get("out"):
            out = Path(rec["out"])
            if out.parent == results and artifact_done(rec, out):
                res[out.stem] = json.loads(out.read_text())
    summary = {"generated_at": now_iso(), "registry_sha256": REGISTRY_SHA, "jobs": st["jobs"], "results": res,
               "note": "Prospective, registered, shadow-only results. No model is promoted or delivered by this pipeline."}
    tmp = results / ".summary.tmp"
    tmp.write_text(json.dumps(summary, indent=1, default=str))
    os.replace(tmp, results / "summary.json")
    return summary


def tick():
    with scheduler_lock() as acquired:
        if acquired:
            run_tick()
    if STUDY == "r3" and MASTER_V1_FILE.is_file() and not os.environ.get("SLEDGEHAMMER_SKIP_MASTER_V1"):
        env = dict(os.environ, SLEDGEHAMMER_STUDY="master_v1", SLEDGEHAMMER_DATA=str(ROOT / "research_master_v1"),
                   SLEDGEHAMMER_REGISTRY_SHA=MASTER_V1_SHA, SLEDGEHAMMER_REGISTRY_FILE=str(MASTER_V1_FILE),
                   SLEDGEHAMMER_REMOTE="/home/opc/dual-ai-alerts/research_exports/master_v1")
        try:
            subprocess.run([sys.executable, str(Path(__file__).resolve()), "tick"], env=env, timeout=5 * 3600)
        except (OSError, subprocess.TimeoutExpired) as exc:
            log("master_v1_tick_failed", error=str(exc))


def run_tick():
    st = load_state()
    st["errors"] = []
    try:
        p = plan()
        w = {k: tuple(epoch(x) for x in v) for k, v in p["windows"].items()}
        now = time.time()
        inputs = set()
        for phase in ("fit", "calibration", "prospective"):
            if now < w[phase][1]:
                continue
            try:
                if pull(st, phase, p):
                    inputs.add(phase)
            except Exception as exc:             # noqa: BLE001
                st["errors"].append(f"pull {phase}: {exc}")
        if {"fit", "calibration"} <= inputs and w["calibration"][1] <= now:
            code = code_dir(p)
            for name, argv, out in job_specs(p, "freeze"):
                run_job(st, code, name, argv, out, deadline=w["prospective"][0])
                save_state(st)
        elif now >= w["prospective"][0] and not st.get("freeze_absent_noted"):
            st["freeze_absent_noted"] = True
            message(st, "⛔ Prospective opened without verified fit+calibration exports on the desktop: no models frozen.")
        if "prospective" in inputs and w["prospective"][1] <= now:
            code = code_dir(p)
            specs = job_specs(p, "evaluate")
            for name, argv, out in specs:
                if name.startswith("eval-") and not name.startswith("eval-exit"):
                    freeze = st["jobs"].get("freeze-" + name.split("-", 1)[1], {})
                    path = DATA / "artifacts" / f"{name.split('-', 1)[1]}.json"
                    if not artifact_done(freeze, path):
                        st["jobs"][name] = {"status": "NO_FROZEN_ARTIFACT", "at": now_iso()}
                        continue
                run_job(st, code, name, argv, out)
                save_state(st)
            states = [st["jobs"].get(name, {}).get("status") for name, _, _ in specs]
            terminal = {"DONE", "FAILED_FINAL", "NO_FROZEN_ARTIFACT"}
            if all(status in terminal for status in states) and not st.get("results_noted"):
                summary = summarize(st)
                st["results_noted"] = True
                done_count = states.count("DONE")
                verdict = "report unavailable"
                if STUDY != "r3":
                    message(st, f"📊 {STUDY} prospective evaluation finished: {done_count}/{len(states)} jobs validated. "
                                f"Results: {DATA.name}/results/summary.json (shadow only; nothing promoted).")
                    raise StopIteration
                try:                                     # Dec 11 package: registered metrics only, never estimates
                    import sledgehammer_results_report as report
                    text, verdict, _, _ = report.render(summary)
                    tmp = DATA / "results" / ".REPORT.md.tmp"
                    tmp.write_text(text, encoding="utf-8")
                    os.replace(tmp, DATA / "results" / "REPORT.md")
                except Exception as exc:                 # noqa: BLE001 - the summary itself is already saved
                    st["errors"].append(f"report: {type(exc).__name__}: {exc}")
                message(st, f"📊 r3 prospective evaluation finished: {done_count}/{len(states)} validated jobs. "
                            f"85% profitable-scalp target: {verdict}. Report: research_r3/results/REPORT.md")
    except StopIteration:
        pass
    except Exception as exc:                     # noqa: BLE001
        st["errors"].append(f"{type(exc).__name__}: {exc}")
        log("tick_failed", error=str(exc))
    jobs = st.get("jobs", {})
    done = sum(1 for j in jobs.values() if j.get("status") == "DONE")
    st["ai_status"] = (f"{done}/{len(jobs)} research jobs done" if jobs else "waiting for registered exports")
    free, mem = resources()
    status = {"at": time.time(), "disk_free_gb": free, "mem_free_gb": mem, "ai_status": st["ai_status"],
              "errors": st["errors"][:5], "messages": st.get("messages", [])[-10:]}
    if os.environ.get("SLEDGEHAMMER_NO_PUSH"):           # dress rehearsal: never reaches the owner's Telegram
        save_state(st)
        return
    try:
        name = "desktop_status.json" if STUDY == "r3" else f"desktop_status_{STUDY}.json"
        r = ssh(f"mkdir -p ~/dual-ai-alerts/ops && cat > ~/dual-ai-alerts/ops/{name}.tmp && "
                f"mv ~/dual-ai-alerts/ops/{name}.tmp ~/dual-ai-alerts/ops/{name}",
                stdin=json.dumps(status).encode())
        if r.returncode:
            log("status_push_failed", error=r.stderr[-200:])
    except Exception as exc:                     # noqa: BLE001
        log("status_push_failed", error=str(exc))
    save_state(st)


if __name__ == "__main__":
    tick() if sys.argv[1:] in ([], ["tick"]) else print(json.dumps(load_state(), indent=1, default=str))
