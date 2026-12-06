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
import hashlib
import io
import json
import os
import shutil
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
GIT_BIN = Path(r"C:\Program Files\Git\usr\bin")
KEY = Path.home() / ".ssh" / "oracle-codespace-deploy"
HOST = "opc@129.146.120.195"
REMOTE = os.environ.get("SLEDGEHAMMER_REMOTE", "/home/opc/dual-ai-alerts/research_exports/r3")
REGISTRY_SHA = os.environ.get("SLEDGEHAMMER_REGISTRY_SHA", "63e32d7379bb0cf06b84f7f4bbba5b7c114e656d98995b073211ee7668ef47eb")
REGISTRY_FILE = Path(os.environ.get("SLEDGEHAMMER_REGISTRY_FILE", REPO / "research_artifacts" / "cohorts" / "sledgehammer-cohort-20261208-r3.json"))
DELAYS = (3, 5, 10, 15)
MIN_FREE_GB, MIN_MEM_GB = 3.0, 1.5
STATE = DATA / "pipeline_state.json"
LOG = DATA / "pipeline.log"


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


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


def ssh(cmd, stdin=None, timeout=120):
    return subprocess.run([str(GIT_BIN / "ssh.exe"), "-i", str(KEY), "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
                           "-o", "ConnectTimeout=20", HOST, cmd], input=stdin, capture_output=True, timeout=timeout)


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
    free = shutil.disk_usage(ROOT).free / 1e9
    mem = None
    try:
        import ctypes

        class MS(ctypes.Structure):
            _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                        ("avail", ctypes.c_ulonglong), ("tp", ctypes.c_ulonglong), ("ap", ctypes.c_ulonglong),
                        ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("ae", ctypes.c_ulonglong)]
        m = MS()
        m.l = ctypes.sizeof(MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        mem = m.avail / 1e9
    except Exception:                            # noqa: BLE001
        pass
    return round(free, 2), None if mem is None else round(mem, 2)


# ------------------------------------------------------------------------------------------------ pull + verify
def verify_phase(d):
    raw = (d / "phase_manifest.json").read_bytes()
    if (d / "DONE").read_text().split()[0] != hashlib.sha256(raw).hexdigest():
        raise RuntimeError("DONE digest does not match the phase manifest")
    m = json.loads(raw)
    if m["registry_sha256"] != REGISTRY_SHA:
        raise RuntimeError("export bound to another registry")
    for rel, info in m["files"].items():
        p = d / rel
        if not p.is_file() or p.stat().st_size != info["bytes"] or sha_file(p) != info["sha256"]:
            raise RuntimeError(f"file mismatch: {rel}")
    return m


def pull(st, phase):
    dest = DATA / phase
    if (dest / "VERIFIED").exists():
        return True
    r = ssh(f"test -f {REMOTE}/{phase}/DONE && echo READY")
    if b"READY" not in r.stdout:
        return False
    tmp = DATA / f".{phase}.partial"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    r = ssh(f"cd {REMOTE}/{phase} && tar -cf - .", timeout=1800)
    if r.returncode:
        raise RuntimeError(f"pull failed: {r.stderr[-200:]!r}")
    with tarfile.open(fileobj=io.BytesIO(r.stdout)) as tf:
        tf.extractall(tmp, filter="data")
    m = verify_phase(tmp)
    shutil.rmtree(dest, ignore_errors=True)
    os.replace(tmp, dest)
    (dest / "VERIFIED").write_text(now_iso())
    log("pulled", phase=phase, files=len(m["files"]))
    message(st, f"✅ Desktop received and verified the {phase} export ({len(m['files'])} files).")
    return True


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


def job_specs(p, stage):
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


def run_job(st, code, name, argv, out, deadline=None):
    rec = st["jobs"].setdefault(name, {})
    if rec.get("status") in ("DONE", "MISSED", "FAILED_FINAL", "SKIPPED_NO_INPUT"):
        return
    if deadline and time.time() >= deadline:
        rec.update(status="MISSED", at=now_iso())
        message(st, f"⛔ {name}: freeze deadline missed - this model is void for the cohort (no late freeze).")
        return
    free, mem = resources()
    if free < MIN_FREE_GB or (mem is not None and mem < MIN_MEM_GB):
        rec.update(status="WAITING_RESOURCES", at=now_iso(), free_gb=free, mem_gb=mem)
        if not rec.get("warned"):
            rec["warned"] = True
            message(st, f"⚠️ Desktop resources low for {name} (disk {free} GB, memory {mem} GB free); waiting.")
        return
    args = []
    for a in argv:
        if a.startswith("@sha:"):
            p = Path(a[5:])
            if not p.exists():
                rec.update(status="SKIPPED_NO_INPUT", at=now_iso(), missing=str(p))
                return
            a = sha_file(p)
        args.append(a)
    out.parent.mkdir(parents=True, exist_ok=True)
    started = time.time()
    r = subprocess.run([str(PY), str(code / "scripts" / args[0]), *args[1:]], capture_output=True, text=True,
                       cwd=str(code / "scripts"), timeout=4 * 3600)
    (DATA / "logs").mkdir(exist_ok=True)
    (DATA / "logs" / f"{name}.log").write_text(r.stdout + "\n--- stderr ---\n" + r.stderr)
    if r.returncode == 0:
        if not name.startswith(("freeze-", "enginec-examples-")):   # those tools write their own artifact
            out.write_text(r.stdout)
        rec.update(status="DONE", at=now_iso(), seconds=round(time.time() - started), out=str(out))
        log("job_done", job=name, seconds=rec["seconds"])
    else:
        rec["tries"] = rec.get("tries", 0) + 1
        rec.update(status="FAILED_FINAL" if rec["tries"] >= 2 else "FAILED", at=now_iso(), error=r.stderr[-400:])
        log("job_failed", job=name, error=r.stderr[-400:])
        if rec["status"] == "FAILED_FINAL":
            message(st, f"🚨 Desktop job {name} failed twice: {r.stderr.strip().splitlines()[-1][:160] if r.stderr.strip() else 'see log'}")


def summarize(st):
    res = {}
    for f in sorted((DATA / "results").glob("*.json")):
        try:
            res[f.stem] = json.loads(f.read_text())
        except ValueError:
            res[f.stem] = {"unparsed": f.read_text()[:500]}
    summary = {"generated_at": now_iso(), "registry_sha256": REGISTRY_SHA, "jobs": st["jobs"], "results": res,
               "note": "Prospective, registered, shadow-only results. No model is promoted or delivered by this pipeline."}
    (DATA / "results" / "summary.json").write_text(json.dumps(summary, indent=1, default=str))
    return summary


def tick():
    st = load_state()
    st["errors"] = []
    try:
        p = plan()
        w = {k: tuple(epoch(x) for x in v) for k, v in p["windows"].items()}
        now = time.time()
        for phase in ("fit", "calibration", "prospective"):
            try:
                pull(st, phase)
            except Exception as exc:             # noqa: BLE001
                st["errors"].append(f"pull {phase}: {exc}")
        if (DATA / "fit" / "VERIFIED").exists() and (DATA / "calibration" / "VERIFIED").exists() \
                and w["calibration"][1] <= now:
            code = code_dir(p)
            for name, argv, out in job_specs(p, "freeze"):
                run_job(st, code, name, argv, out, deadline=w["prospective"][0])
                save_state(st)
        elif now >= w["prospective"][0] and not st.get("freeze_absent_noted"):
            st["freeze_absent_noted"] = True
            message(st, "⛔ Prospective opened without verified fit+calibration exports on the desktop: no models frozen.")
        if (DATA / "prospective" / "VERIFIED").exists():
            code = code_dir(p)
            for name, argv, out in job_specs(p, "evaluate"):
                if name.startswith("eval-exit") or (DATA / "artifacts" / f"{name.split('-', 1)[1]}.json").exists():
                    run_job(st, code, name, argv, out)
                    save_state(st)
            if not st.get("results_noted"):
                summarize(st)
                st["results_noted"] = True
                message(st, "📊 Registered prospective evaluation finished on the desktop: results/summary.json ready for the report.")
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
        r = ssh("mkdir -p ~/dual-ai-alerts/ops && cat > ~/dual-ai-alerts/ops/desktop_status.json.tmp && "
                "mv ~/dual-ai-alerts/ops/desktop_status.json.tmp ~/dual-ai-alerts/ops/desktop_status.json",
                stdin=json.dumps(status).encode())
        if r.returncode:
            log("status_push_failed", error=r.stderr[-200:])
    except Exception as exc:                     # noqa: BLE001
        log("status_push_failed", error=str(exc))
    save_state(st)


if __name__ == "__main__":
    tick() if sys.argv[1:] in ([], ["tick"]) else print(json.dumps(load_state(), indent=1, default=str))
