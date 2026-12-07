"""SLEDGEHAMMER unattended operations on Oracle (systemd timer, independent of any AI chat session).

`tick` (every 10 minutes) does, in order and each step isolated so one failure never stops the others:
  1. STORAGE: disk free, journal/database/WAL sizes and growth, projected days to the 10 GB installer gate and to
     full. Levels OK > 20 GB, WARN <= 20, CRITICAL <= 15, BLOCK <= 10 (writes ops/STORAGE_BLOCK so installers and
     nonessential jobs stop), EMERGENCY <= 5. One Telegram notice per level change (and a reminder every 12 h while at
     CRITICAL or worse). Safe mitigation deletes ONLY this tool's own expendable scratch files (`/tmp/sledgehammer-ops-*`
     older than 2 days). It never deletes databases, journals, exports, archives or research records.
  2. DATA HEALTH + SELF-HEALING: newest-row age per source (Coinbase/Kraken book seconds and raw trades, 10-level
     depth, extra venues, derivatives, cross-market, Kalshi quotes via 8770, MASTER v0 / BIDSHADOW shadow files,
     8768 journal). A collector that is running but not writing is restarted with bounded backoff (at most 3
     restarts per unit per 6 h, >= 15 min apart); after that it is reported, never restart-looped. Also: collector
     CPU throttling, "database is locked" bursts, low memory, failed units. Missing data is reported, never filled.
  3. REGISTERED EXPORTS: when a phase of the authoritative registry has ended (and, for fit/calibration, before the
     prospective opening), runs the pinned-code exports once: quote snapshot + quote bundle, executed flow, 10-level
     depth, derivatives and extra-venue snapshots, each with SHA-256, into ~/dual-ai-alerts/research_exports/r3/<phase>/.
     Code comes from `git archive <code_commit>` and must pass `registry_fingerprints.py verify` first.
  4. HEALTH REPORT at 01:00 and 13:00 UTC (6 AM / 6 PM Arizona): one concise Telegram message.
Telegram goes through the existing 8770 outbox (kind WATCHDOG, policy-checked by the one sender). Every event is
appended to ops/ops_events.log. No orders, no account access, no protected outcomes read.
"""
import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HOME = Path.home()
BASE = HOME / "dual-ai-alerts"
OPS = BASE / "ops"
STATE = OPS / "ops_state.json"
# A second registered study runs as its own instance of this script (SLEDGEHAMMER_STUDY), with its own export
# directory, registry checksum and export state; "r3" is the default and is unchanged.
STUDY = os.environ.get("SLEDGEHAMMER_STUDY", "r3")
EXPORT_STATE = OPS / ("ops_exports_state.json" if STUDY == "r3" else f"ops_exports_state_{STUDY}.json")
LOG = OPS / "ops_events.log"
BLOCK_FLAG = OPS / "STORAGE_BLOCK"
DESKTOP_STATUS = OPS / "desktop_status.json"
NOTIFY_DB = BASE / "scalp" / "notify.sqlite3"
JOURNAL = HOME / "kalshi-preview-upgrade" / "logs" / "upgraded-live-8768.db"
RETIRED = HOME / "kalshi-ai-trading-bot" / "data" / "signals_monitor.db"
REPO = HOME / "kalshi-ai-trading-bot"
VENV_PY = REPO / ".venv" / "bin" / "python"
EXPORTS = Path(os.environ.get("SLEDGEHAMMER_EXPORTS", BASE / "research_exports" / "r3"))
CODE_ROOT = BASE / "research_code"
REGISTRY_COMMIT = "ad9d226"            # commit that added the r3 registry file
REGISTRY_PATH = "research_artifacts/cohorts/sledgehammer-cohort-20261208-r3.json"
REGISTRY_SHA = os.environ.get("SLEDGEHAMMER_REGISTRY_SHA", "63e32d7379bb0cf06b84f7f4bbba5b7c114e656d98995b073211ee7668ef47eb")
REHEARSAL_REGISTRY = os.environ.get("SLEDGEHAMMER_REHEARSAL_REGISTRY")   # dress rehearsal only: local file, never r3
BRANCH = "fix/opening-selection-learning"
# MASTER v1 executable study, adopted 2026-12-07 (research_artifacts/cohorts/MASTER_V1_ADOPTED.txt)
MASTER_V1_EXPORTS = BASE / "research_exports" / "master_v1"
MASTER_V1_SHA = "8ec8e06adfd3f0e2f29e8deb3a76cee7891fed91007b15f8fc9b5838abe448cb"
RECORDER = BASE / "scalp" / "master_shadow.jsonl"
MAX_RECORDER_SLICE_BYTES = 32 * 1024 * 1024      # research_master_feature_packet refuses larger recorder files

LEVELS = ((5, "EMERGENCY"), (10, "BLOCK"), (15, "CRITICAL"), (20, "WARN"))
RANK = {"OK": 0, "WARN": 1, "CRITICAL": 2, "BLOCK": 3, "EMERGENCY": 4}
MAX_EXPORT_SOURCE_AGE_S = 7 * 24 * 3600
EXPORT_MIN_FREE_GB = 5.0                # a phase export writes ~0.2 GB; keep the 5 GB EMERGENCY reserve for live services
RESTART_LIMIT, RESTART_WINDOW_S, RESTART_GAP_S = 3, 6 * 3600, 900
REPORT_HOURS_UTC = (1, 13)

# name -> (kind, target, stale_after_s, systemd unit to restart or None = report only)
SOURCES = {
    "coinbase_book": ("rows", ("orderbook_research.sqlite3", "book_seconds", "ts", "coinbase"), 180, "kalshi-orderbook"),
    "kraken_book": ("rows", ("orderbook_research.sqlite3", "book_seconds", "ts", "kraken"), 180, "kalshi-orderbook"),
    "coinbase_trades": ("rows", ("orderbook_research.sqlite3", "trades", "received_ts", "coinbase"), 300, "kalshi-orderbook"),
    "kraken_trades": ("rows", ("orderbook_research.sqlite3", "trades", "received_ts", "kraken"), 600, "kalshi-orderbook"),
    "depth_10_level": ("rows", ("orderbook_levels.sqlite3", "book_levels", "ts", None), 300, "kalshi-orderbook"),
    "extra_venues": ("rows", ("xvenue/xvenue.sqlite3", "xv_seconds", "ts", None), 600, "kalshi-xvenue"),
    "derivatives": ("mtime", ("derivatives/derivatives.sqlite3",), 1200, "kalshi-derivatives"),
    "cross_market": ("mtime", ("crossmarket.sqlite3",), 600, "kalshi-crossmarket"),
    "kalshi_quotes_8770": ("mtime", ("scalp/scalp_latest.json",), 180, "kalshi-smart-scalp"),
    "master_v0_shadow": ("mtime", ("scalp/master_shadow.jsonl",), 900, None),
    "bidshadow_1": ("mtime", ("scalp/bid_shadow.jsonl",), 900, None),
    "journal_8768": ("mtime", (str(JOURNAL),), 300, None),
}
UNITS = ("kalshi-orderbook", "kalshi-xvenue", "kalshi-derivatives", "kalshi-crossmarket", "kalshi-smart-scalp",
         "kalshi-scalp-telegram", "kalshi-scalp-account", "kalshi-dual-ai-alerts")


def now_iso(t=None):
    return datetime.fromtimestamp(t or time.time(), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(event, **kw):
    OPS.mkdir(parents=True, exist_ok=True)
    if LOG.exists() and LOG.stat().st_size > 5_000_000:
        os.replace(LOG, LOG.with_suffix(".log.1"))
    with LOG.open("a") as f:
        f.write(json.dumps({"at": now_iso(), "event": event, **kw}, default=str) + "\n")


def load_state(path=None):
    try:
        return json.loads((path or STATE).read_text())
    except (OSError, ValueError):
        return {}


def save_state(st, path=None):
    path = path or STATE
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1, default=str))
    os.replace(tmp, path)


# ------------------------------------------------------------------------------------------------ Telegram
def notify(st, key, text, now):
    """Queue one WATCHDOG notice through the 8770 outbox; re-queue (max 3 tries) if the sender dropped it as stale."""
    pend = st.setdefault("pending_notices", {})
    try:
        db = sqlite3.connect(NOTIFY_DB, timeout=2, isolation_level=None)
        db.execute("PRAGMA busy_timeout=2000")
        dedup = f"OPS|{key}|{int(now)}"
        db.execute("INSERT OR IGNORE INTO notices(created_at,kind,priority,dedup_key,text) VALUES(?,?,?,?,?)",
                   (now, "WATCHDOG", 4 if text.startswith(("🚨", "⚠")) else 2, dedup, text[:3500]))   # P_URGENT / P_INFO
        db.close()
        pend[dedup] = {"text": text, "tries": pend.get(dedup, {}).get("tries", 0) + 1, "key": key}
        log("notify_queued", key=key, text=text[:300])
    except sqlite3.Error as exc:
        log("notify_failed", key=key, error=str(exc))


def notify_once(st, key, text, now, every_s=12 * 3600):
    """notify() at most once per key per `every_s` (conditions re-checked every tick must not flood Telegram)."""
    sent = st.setdefault("notice_last", {})
    if now - sent.get(key, 0) < every_s:
        return False
    sent[key] = now
    notify(st, key, text, now)
    return True


def retry_dropped(st, now):
    pend = st.get("pending_notices", {})
    if not pend:
        return
    try:
        db = sqlite3.connect(f"file:{NOTIFY_DB}?mode=ro", uri=True, timeout=2)
        for dedup in list(pend):
            row = db.execute("SELECT status FROM notices WHERE dedup_key=?", (dedup,)).fetchone()
            status = row[0] if row else None
            if status in ("SENT",) or status is None:
                pend.pop(dedup)
            elif status not in ("QUEUED", "SENDING"):
                info = pend.pop(dedup)
                log("notify_dropped", key=info["key"], status=status, tries=info["tries"])
                if info["tries"] < 3 and status not in ("KIND_DISABLED_NOT_SENT", "POLICY_BLOCKED"):
                    st["pending_notices"] = pend
                    notify(st, info["key"], info["text"], now + 1)
                    pend = st["pending_notices"]
        db.close()
    except sqlite3.Error as exc:
        log("notify_check_failed", error=str(exc))


# ------------------------------------------------------------------------------------------------ storage
def storage_level(free_gb):
    for limit, name in LEVELS:
        if free_gb <= limit:
            return name
    return "OK"


def growth_per_day(samples, horizon_s=24 * 3600, min_span_s=3 * 3600):
    """samples: [[t, bytes], ...] -> bytes/day from the oldest sample within the horizon (None if too short)."""
    if len(samples) < 2:
        return None
    t1, b1 = samples[-1]
    old = [s for s in samples if t1 - s[0] <= horizon_s]
    t0, b0 = old[0]
    if t1 - t0 < min_span_s:
        return None
    return (b1 - b0) / (t1 - t0) * 86400


def days_until(free_gb, target_gb, per_day_bytes):
    if not per_day_bytes or per_day_bytes <= 0:
        return None
    return max(0.0, (free_gb - target_gb) * 1e9 / per_day_bytes)


def storage(st, now):
    du = shutil.disk_usage("/")
    free_gb = du.free / 1e9
    sizes = {}
    for p in (JOURNAL, Path(str(JOURNAL) + "-wal"), BASE / "orderbook_research.sqlite3",
              BASE / "orderbook_research.sqlite3-wal", BASE / "orderbook_levels.sqlite3", BASE / "crossmarket.sqlite3",
              RETIRED, EXPORTS):
        try:
            sizes[p.name if p != EXPORTS else "research_exports"] = (
                sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.is_dir() else p.stat().st_size)
        except OSError:
            pass
    hist = st.setdefault("disk_samples", [])
    if hist and du.used < hist[-1][1] - 1e9:            # an authorized cleanup freed space: restart the growth history
        log("disk_history_reset", freed_gb=round((hist[-1][1] - du.used) / 1e9, 2))
        hist.clear()
    hist.append([now, du.used])
    st["disk_samples"] = [s for s in hist if now - s[0] <= 3 * 86400][-500:]
    jh = st.setdefault("journal_samples", [])
    if JOURNAL.name in sizes:
        jh.append([now, sizes[JOURNAL.name]])
        st["journal_samples"] = [s for s in jh if now - s[0] <= 3 * 86400][-500:]
    used_rate = growth_per_day(st["disk_samples"])
    journal_rate = growth_per_day(st["journal_samples"])
    if used_rate is None and journal_rate:              # until the disk history is long enough, project from the journal
        used_rate = journal_rate * 1.2
    level = storage_level(free_gb)
    info = {"free_gb": round(free_gb, 2), "level": level, "disk_growth_gb_day": round(used_rate / 1e9, 2) if used_rate else None,
            "journal_growth_gb_day": round((growth_per_day(st["journal_samples"]) or 0) / 1e9, 2) or None,
            "days_to_10gb_gate": None if used_rate is None else round(days_until(free_gb, 10, used_rate) or 0, 1),
            "days_to_full": None if used_rate is None else round(days_until(free_gb, 0.5, used_rate) or 0, 1),
            "sizes_gb": {k: round(v / 1e9, 2) for k, v in sizes.items()}}
    prev = st.get("storage_level", "OK")
    # hysteresis: the lifecycle job's temporary files swing free space by ~1 GB; improve only with 1 GB of margin
    prev_limit = dict((n, l) for l, n in LEVELS).get(prev)
    if RANK[level] < RANK[prev] and prev_limit is not None and free_gb <= prev_limit + 1.0:
        level = prev
    info["level"] = level
    if RANK[level] >= RANK["BLOCK"]:
        BLOCK_FLAG.write_text(json.dumps(info))
    elif BLOCK_FLAG.exists():
        BLOCK_FLAG.unlink()
    remind = RANK[level] >= RANK["CRITICAL"] and now - st.get("storage_alert_at", 0) > 12 * 3600
    if level != prev or remind:
        word = "RECOVERED" if RANK[level] < RANK[prev] else level
        proj = (f" · ~{info['days_to_10gb_gate']} d to the 10 GB install gate, ~{info['days_to_full']} d to full"
                if info["days_to_full"] is not None else " · growth rate still being measured")
        action = {"OK": "none", "WARN": "none yet - agents prepare the journal-retention run",
                  "CRITICAL": "authorize the 8768 journal-retention run (docs/SLEDGEHAMMER1_STORAGE_PLAN.md)",
                  "BLOCK": "authorize journal retention now; installs and nonessential jobs are paused",
                  "EMERGENCY": "URGENT: authorize journal retention now; services may stop when the disk fills"}[level]
        notify(st, f"storage-{level}",
               f"⚠️ SLEDGEHAMMER STORAGE {word}\nOracle free {info['free_gb']:.1f} GB{proj}\nOwner action: {action}", now)
        st["storage_alert_at"] = now
    st["storage_level"] = level
    if RANK[level] >= RANK["CRITICAL"]:
        for f in Path("/tmp").glob("sledgehammer-ops-*"):
            try:
                if now - f.stat().st_mtime > 2 * 86400:
                    shutil.rmtree(f) if f.is_dir() else f.unlink()
                    log("mitigation_removed_scratch", path=str(f))
            except OSError:
                pass
    return info


# ------------------------------------------------------------------------------------------------ data health
def newest(kind, target, now):
    if kind == "mtime":
        p = Path(target[0]) if target[0].startswith("/") else BASE / target[0]
        ts = [q.stat().st_mtime for q in (p, Path(str(p) + "-wal")) if q.exists()]
        return max(ts) if ts else None
    db_name, table, col, venue = target
    q = f"SELECT MAX({col}) FROM {table} WHERE {col}>=?" + (" AND +venue=?" if venue else "")
    try:
        db = sqlite3.connect(f"file:{BASE / db_name}?mode=ro", uri=True, timeout=2)
        db.execute("PRAGMA busy_timeout=2000")
        row = db.execute(q, (now - 3600, venue) if venue else (now - 3600,)).fetchone()
        db.close()
        return row[0]
    except sqlite3.Error:
        return None


def sh(*cmd, timeout=60):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 99, str(exc)


def may_restart(st, unit, now):
    hist = [t for t in st.setdefault("restarts", {}).get(unit, []) if now - t < RESTART_WINDOW_S]
    st["restarts"][unit] = hist
    return len(hist) < RESTART_LIMIT and (not hist or now - hist[-1] >= RESTART_GAP_S)


def _age(ages, key):
    """Age in seconds, 1e9 when unknown (0 s is fresh, not missing)."""
    v = ages.get(key)
    return 1e9 if v is None else v


def health(st, now):
    ages, problems = {}, []
    stale_units = {}
    for name, (kind, target, limit, unit) in SOURCES.items():
        t = newest(kind, target, now)
        age = None if t is None else max(0.0, now - t)
        ages[name] = None if age is None else round(age)
        if age is None or age > limit:
            problems.append(f"{name} stale ({'no data' if age is None else f'{age/60:.0f} min'})")
            if unit:
                stale_units.setdefault(unit, []).append(name)
    for unit in UNITS:
        code, out = sh("systemctl", "is-active", unit)
        if out.strip() != "active":
            problems.append(f"{unit} {out.strip() or 'unknown'}")
            stale_units.setdefault(unit, []).append("unit not active")
    for unit, why in stale_units.items():
        if may_restart(st, unit, now):
            code, out = sh("sudo", "-n", "/usr/bin/systemctl", "restart", unit, timeout=90)
            st["restarts"][unit].append(now)
            log("self_heal_restart", unit=unit, reason=why, ok=code == 0, out=out[-300:])
            notify(st, f"restart-{unit}", f"🔧 SLEDGEHAMMER AUTO-RECOVERY\nRestarted {unit} ({', '.join(why)})"
                                          f"\nOwner action: none", now)
        else:
            key = f"restart-limit-{unit}"
            if now - st.setdefault("limit_alert", {}).get(unit, 0) > 6 * 3600:
                st["limit_alert"][unit] = now
                log("self_heal_limit", unit=unit, reason=why)
                notify(st, key, f"🚨 SLEDGEHAMMER DATA FAILURE\n{unit}: {', '.join(why)}; auto-restart limit reached"
                                f"\nOwner action: none yet - agents will investigate; data gap recorded, not filled", now)
    # collector CPU throttling since the last tick
    try:
        cs = dict(line.split() for line in Path("/sys/fs/cgroup/system.slice/kalshi-orderbook.service/cpu.stat").read_text().splitlines())
        cur = [int(cs["nr_periods"]), int(cs["nr_throttled"])]
        last = st.get("cpu_counters")
        st["cpu_counters"] = cur
        if last and cur[0] > last[0]:
            ratio = (cur[1] - last[1]) / (cur[0] - last[0])
            st["collector_throttle_pct"] = round(100 * ratio, 1)
            if ratio > 0.3:
                problems.append(f"collector CPU-throttled {100*ratio:.0f}% of periods")
    except (OSError, KeyError, ValueError):
        pass
    code, out = sh("journalctl", "-u", "kalshi-orderbook", "-u", "kalshi-smart-scalp", "--since", "-11 min",
                   "--no-pager", "-q")
    locks = out.count("database is locked")
    if locks:
        problems.append(f"{locks} 'database is locked' log lines in 10 min")
    try:
        mem = {l.split(":")[0]: int(l.split()[1]) for l in Path("/proc/meminfo").read_text().splitlines()}
        st["mem_available_mb"] = mem["MemAvailable"] // 1024
        if mem["MemAvailable"] < 300 * 1024:
            problems.append(f"low memory ({mem['MemAvailable'] // 1024} MB available)")
    except (OSError, KeyError, ValueError):
        pass
    st["ages"], st["problems"] = ages, problems
    if problems:
        log("health_problems", problems=problems)
    return ages, problems


def coverage_12h(now):
    out = {}
    try:
        db = sqlite3.connect(f"file:{BASE / 'orderbook_research.sqlite3'}?mode=ro", uri=True, timeout=2)
        db.execute("PRAGMA busy_timeout=2000")
        for venue, n in db.execute("SELECT venue, COUNT(*) FROM book_seconds WHERE ts>=? GROUP BY venue", (now - 43200,)):
            out[venue] = round(100 * n / 43200, 1)
        db.close()
    except sqlite3.Error:
        pass
    return out


# ------------------------------------------------------------------------------------------------ registered exports
def registry_plan():
    raw = (EXPORTS / "registry.json").read_bytes() if (EXPORTS / "registry.json").exists() else None
    if raw is None and REHEARSAL_REGISTRY:
        raw = Path(REHEARSAL_REGISTRY).read_bytes()
        EXPORTS.mkdir(parents=True, exist_ok=True)
        (EXPORTS / "registry.json").write_bytes(raw)
    if raw is None:
        sh("git", "-C", str(REPO), "fetch", "-q", "--no-tags", "origin", f"+refs/heads/{BRANCH}:refs/remotes/origin/{BRANCH}",
           timeout=120)
        r = subprocess.run(["git", "-C", str(REPO), "show", f"{REGISTRY_COMMIT}:{REGISTRY_PATH}"], capture_output=True)
        raw = r.stdout
        if hashlib.sha256(raw).hexdigest() != REGISTRY_SHA:
            raise RuntimeError("registry checksum mismatch")
        EXPORTS.mkdir(parents=True, exist_ok=True)
        (EXPORTS / "registry.json").write_bytes(raw)
    if hashlib.sha256(raw).hexdigest() != REGISTRY_SHA:
        raise RuntimeError("stored registry checksum mismatch")
    return json.loads(raw)


def epoch(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def phase_due(plan, phase, now, done):
    """True when this phase may be exported now (and has not been)."""
    if phase in done:
        return False
    lo, hi = (epoch(x) for x in plan["windows"][phase])
    pro = epoch(plan["windows"]["prospective"][0])
    if now < hi + 600 or now >= lo + MAX_EXPORT_SOURCE_AGE_S:
        return False
    return phase == "prospective" or now < pro


def code_dir(plan):
    d = CODE_ROOT / plan["code_commit"]
    if not (d / "scripts" / "registry_fingerprints.py").exists():
        tmp = CODE_ROOT / (plan["code_commit"] + ".tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        arch = subprocess.run(["git", "-C", str(REPO), "archive", plan["code_commit"], "scripts"], capture_output=True, check=True)
        subprocess.run(["tar", "-x", "-C", str(tmp)], input=arch.stdout, check=True)
        os.replace(tmp, d)
    code, out = sh(str(VENV_PY), str(d / "scripts" / "registry_fingerprints.py"), "verify", "--registry",
                   str(EXPORTS / "registry.json"), "--registry-sha256", REGISTRY_SHA, timeout=120)
    if code:
        raise RuntimeError(f"fingerprint verification failed: {out[-300:]}")
    return d


def sha_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def table_snapshot(src, out, tables, lo, hi):
    """Copy [lo, hi) rows of (table, ts_column, per_venue) into a standalone sidecar-free SQLite file."""
    s = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=5)
    s.execute("PRAGMA query_only=ON")
    d = sqlite3.connect(out)
    d.execute("PRAGMA journal_mode=DELETE")
    counts = {}
    for table, col, per_venue in tables:
        ddl = s.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
        if not ddl:
            continue
        d.execute(ddl[0])
        n = 0
        venues = [v for (v,) in s.execute(f"SELECT DISTINCT venue FROM {table}")] if per_venue else [None]
        for v in venues:
            q = f"SELECT * FROM {table} WHERE " + ("venue=? AND " if v else "") + f"{col}>=? AND {col}<? ORDER BY {col}"
            cursor = s.execute(q, ((v, lo, hi) if v else (lo, hi)))
            while batch := cursor.fetchmany(1024):
                d.executemany(f"INSERT INTO {table} VALUES ({','.join('?' * len(batch[0]))})", batch)
                n += len(batch)
        if col in ("ts",):
            d.execute(f"CREATE INDEX {table}_ts ON {table}(ts)")
        counts[table] = n
    d.commit()
    d.close()
    s.close()
    return counts


def run_export(plan, phase, st, now):
    lo, hi = (epoch(x) for x in plan["windows"][phase])
    out = EXPORTS / phase
    if (out / "DONE").exists():
        raise RuntimeError("existing completion marker requires verification; export preserved")
    if out.exists():
        shutil.rmtree(out)                      # only an incomplete previous attempt (no DONE marker) reaches here
    out.mkdir(parents=True, mode=0o700)
    d = code_dir(plan)
    py = [str(VENV_PY)]                         # priority comes from the unit (Nice=10, best-effort I/O 7)
    reg = ["--registry", str(EXPORTS / "registry.json"), "--registry-sha256", REGISTRY_SHA, "--phase", phase]
    steps = {}
    code, msg = sh(*py, str(d / "scripts" / "snapshot_registered_quotes.py"), "--journal", str(JOURNAL), *reg,
                   "--out", str(out / "snapshot.sqlite3"), timeout=3600)
    steps["snapshot"] = msg.strip()[-400:]
    if code:
        raise RuntimeError(f"snapshot failed: {msg[-300:]}")
    snap_sha = sha_file(out / "snapshot.sqlite3")
    code, msg = sh(*py, str(d / "scripts" / "export_sledgehammer_registered_quotes.py"), *reg, "--snapshot",
                   str(out / "snapshot.sqlite3"), "--snapshot-sha256", snap_sha, "--out", str(out / "quotes"), timeout=3600)
    steps["quotes"] = msg.strip()[-400:]
    if code:
        raise RuntimeError(f"quote export failed: {msg[-300:]}")
    if STUDY == "master_v1":
        steps["recorder"] = recorder_slice(out / "recorder.jsonl", lo, hi)
        return finish_export(plan, phase, out, steps)
    code, msg = sh(*py, str(d / "scripts" / "export_executed_flow.py"), *reg, "--out", str(out / "flow"), timeout=3600)
    steps["executed_flow"] = msg.strip()[-600:]
    if code:
        raise RuntimeError(f"executed-flow export failed: {msg[-300:]}")
    steps["depth"] = table_snapshot(BASE / "orderbook_levels.sqlite3", out / "depth.sqlite3", [("book_levels", "ts", False)], lo, hi)
    steps["derivatives"] = table_snapshot(BASE / "derivatives" / "derivatives.sqlite3", out / "derivatives.sqlite3",
                                          [("deriv_snapshots", "ts", True), ("liquidations", "ts", True), ("gaps", "ts", False)], lo, hi)
    steps["extra_venues"] = table_snapshot(BASE / "xvenue" / "xvenue.sqlite3", out / "xvenue.sqlite3",
                                           [("xv_seconds", "ts", False), ("xv_events", "ts", False)], lo, hi)
    return finish_export(plan, phase, out, steps)


def recorder_slice(target, lo, hi):
    """Copy only this phase's MASTER recorder rows (lo <= ts < hi), byte-for-byte, refusing an oversized slice."""
    rows = size = 0
    with RECORDER.open("rb") as src, target.open("wb") as dst:
        for line in src:
            try:
                ts = json.loads(line)["ts"]
            except (ValueError, KeyError, TypeError):
                continue
            if lo <= ts < hi:
                dst.write(line if line.endswith(b"\n") else line + b"\n")
                rows += 1
                size += len(line)
                if size > MAX_RECORDER_SLICE_BYTES:
                    raise RuntimeError("recorder slice exceeds the registered 32 MiB packet limit")
    if not rows:
        raise RuntimeError("no recorder rows inside the registered phase")
    return {"rows": rows, "bytes": size}


def finish_export(plan, phase, out, steps):
    files = {str(p.relative_to(out)): {"bytes": p.stat().st_size, "sha256": sha_file(p)}
             for p in sorted(out.rglob("*")) if p.is_file()}
    manifest = {"schema": "sledgehammer-phase-export.v1", "phase": phase, "registry_sha256": REGISTRY_SHA,
                "code_commit": plan["code_commit"], "since": plan["windows"][phase][0],
                "until_exclusive": plan["windows"][phase][1], "exported_at": now_iso(), "steps": steps, "files": files}
    raw = (json.dumps(manifest, indent=1, sort_keys=True) + "\n").encode()
    (out / "phase_manifest.json").write_bytes(raw)
    tmp = out / ".DONE.tmp"
    tmp.write_text(hashlib.sha256(raw).hexdigest() + "\n")
    os.replace(tmp, out / "DONE")
    return manifest


def completed_phase(plan, phase):
    folder = EXPORTS / phase
    if not (folder / "DONE").exists():
        return False
    raw = (folder / "phase_manifest.json").read_bytes()
    if (folder / "DONE").read_text().split() != [hashlib.sha256(raw).hexdigest()]:
        raise ValueError("completion marker does not match its manifest")
    packet = json.loads(raw)
    if (packet["schema"] != "sledgehammer-phase-export.v1" or packet["phase"] != phase
            or packet["registry_sha256"] != REGISTRY_SHA or packet["code_commit"] != plan["code_commit"]
            or [packet["since"], packet["until_exclusive"]] != plan["windows"][phase]):
        raise ValueError("completed export lies outside its registered phase")
    required = {"quotes/manifest.json", "quotes/kalshi.jsonl.gz"} | ({"recorder.jsonl"} if STUDY == "master_v1" else set())
    if not required <= packet["files"].keys():
        raise ValueError("completed export is missing quote or recorder artifacts")
    # Check the publication envelope on Oracle. Desktop independently hashes every
    # file before use, without rereading hundreds of MB on Oracle every tick.
    for rel, item in packet["files"].items():
        path = folder / rel
        if (not path.resolve().is_relative_to(folder.resolve()) or path.is_symlink()
                or not path.is_file() or path.stat().st_size != item["bytes"]):
            raise ValueError("completed export files are missing or incomplete")
    return True


def exports(st, now, storage_info):
    try:
        plan = registry_plan()
    except Exception as exc:                     # noqa: BLE001 - reported, never fatal to the tick
        log("registry_unavailable", error=str(exc))
        return
    done, blocked = set(), set()
    for phase in ("fit", "calibration", "prospective"):
        try:
            if completed_phase(plan, phase):
                done.add(phase)
        except (OSError, KeyError, ValueError, TypeError) as exc:
            blocked.add(phase)
            notify_once(st, f"export-invalid-{phase}", f"🚨 SLEDGEHAMMER EXPORT INVALID\n{phase} completion marker failed"
                                                        f" verification: {str(exc)[:200]}\nFiles preserved"
                                                        f"\nOwner action: none yet - agents will investigate", now)
    st["exports_done"] = sorted(done)
    for phase in ("fit", "calibration", "prospective"):
        if phase in blocked or phase in done:
            continue
        if now >= epoch(plan["windows"][phase][0]) + MAX_EXPORT_SOURCE_AGE_S:
            notify_once(st, f"export-retention-{phase}",
                        f"🚨 SLEDGEHAMMER EXPORT MISSED\n{phase} export missed the complete source-retention window"
                        f"\nNo substitute data exported\nOwner action: none", now, every_s=7 * 86400)
            continue
        if not phase_due(plan, phase, now, done):
            continue
        tries = st.setdefault("export_tries", {}).get(phase, 0)
        if tries >= 3:
            continue
        if storage_info["free_gb"] < EXPORT_MIN_FREE_GB:
            notify_once(st, f"export-disk-{phase}", f"🚨 SLEDGEHAMMER EXPORT BLOCKED\n{phase} export needs >= {EXPORT_MIN_FREE_GB} GB free"
                                                f" (now {storage_info['free_gb']:.1f})\nOwner action: authorize journal retention", now, every_s=6 * 3600)
            continue
        st["export_tries"][phase] = tries + 1
        log("export_start", phase=phase, attempt=tries + 1)
        try:
            m = run_export(plan, phase, st, now)
            log("export_done", phase=phase, files=len(m["files"]))
            notify(st, f"export-{phase}", f"✅ SLEDGEHAMMER {'' if STUDY == 'r3' else STUDY.upper() + ' '}{phase.upper()} DATA EXPORTED\n{len(m['files'])} checksummed files"
                                          f"\nOwner action: none", now)
        except Exception as exc:                 # noqa: BLE001
            log("export_failed", phase=phase, attempt=tries + 1, error=str(exc))
            if tries + 1 >= 3:
                notify(st, f"export-fail-{phase}", f"🚨 SLEDGEHAMMER {phase.upper()} EXPORT FAILED (3 attempts)\n{str(exc)[:200]}"
                                                   f"\nOwner action: ask an agent to rerun; no substitute data will be used", now)
        break                                    # at most one export job per tick


# ------------------------------------------------------------------------------------------------ report
def research_phase(now):
    try:
        w = registry_plan()["windows"]
    except Exception:                            # noqa: BLE001
        return "registry unavailable"
    for name, label in (("fit", "training collection"), ("calibration", "calibration collection")):
        lo, hi = (epoch(x) for x in w[name])
        if lo <= now < hi:
            return f"{label} until {w[name][1][5:16].replace('T', ' ')}Z"
    if epoch(w["calibration"][1]) <= now < epoch(w["prospective"][0]):
        return "export + model freeze window"
    lo, hi = (epoch(x) for x in w["prospective"])
    if lo <= now < hi:
        return f"independent prospective test until {w['prospective'][1][5:16].replace('T', ' ')}Z"
    if now >= hi:
        return "prospective complete - evaluation/report"
    return f"waiting for training window ({w['fit'][0][5:16].replace('T', ' ')}Z)"


def report(st, now, storage_info, ages, problems):
    desk = {}
    try:
        desk = json.loads(DESKTOP_STATUS.read_text())
    except (OSError, ValueError):
        pass
    desk_age = now - desk.get("at", 0)
    errs = list(problems)
    if desk_age > 3 * 3600:
        errs.append(f"desktop pipeline silent {desk_age/3600:.0f} h")
    for e in desk.get("errors", []):
        errs.append(f"desktop: {e}")
    level = storage_info["level"]
    health_word = "CRITICAL" if RANK[level] >= RANK["BLOCK"] or len(errs) >= 3 else (
        "DEGRADED" if errs or RANK[level] >= RANK["WARN"] else "HEALTHY")
    cov = coverage_12h(now)
    days = storage_info.get("days_to_full")
    owner = "NONE"
    if RANK[level] >= RANK["CRITICAL"]:
        owner = "Approve the storage plan (delete or offload the verified retired 44 GB database)"
    lines = [
        f"SLEDGEHAMMER HEALTH — {now_iso(now)[5:16].replace('T', ' ')}Z",
        f"SYSTEM HEALTH: {health_word}",
        f"SERVER STORAGE: {storage_info['free_gb']:.1f} GB free ({level})" + (f", ~{days} d to full" if days is not None else ""),
        "DATA COVERAGE 12h: " + ", ".join(f"{k} {v}%" for k, v in sorted(cov.items())) +
        "; Kalshi " + ("OK" if _age(ages, "kalshi_quotes_8770") < 180 else "STALE") +
        "; extra venues/derivs " + ("OK" if _age(ages, "extra_venues") < 600 and _age(ages, "derivatives") < 1200 else "CHECK"),
        "AI STATUS: MASTER v0 + BIDSHADOW-1 shadow " + ("recording" if _age(ages, "master_v0_shadow") < 900 else "STALE") +
        f"; desktop: {desk.get('ai_status', 'no status yet')}",
        f"RESEARCH: {research_phase(now)}; exports done: {', '.join(load_state(EXPORT_STATE).get('exports_done') or []) or 'none'}",
        "ERRORS: " + ("; ".join(errs[:4]) if errs else "none"),
        f"OWNER ACTION: {owner}",
    ]
    notify(st, "health-report", "\n".join(lines), now)
    st["last_report"] = now


def forward_desktop(st, now):
    """Turn new desktop-pipeline messages into notices; alert once per 12 h if the desktop has gone silent > 2 h."""
    try:
        extra = json.loads((OPS / "desktop_status_master_v1.json").read_text())
        seen = st.setdefault("desktop_seen_master_v1", [])
        for m in extra.get("messages", []):
            if m.get("id") not in seen:
                seen.append(m["id"])
                notify(st, f"desktop-mv1-{m['id']}", f"SLEDGEHAMMER DESKTOP · MASTER v1\n{m.get('text', '')[:600]}", now)
        st["desktop_seen_master_v1"] = seen[-60:]
    except (OSError, ValueError, KeyError):
        pass
    try:
        desk = json.loads(DESKTOP_STATUS.read_text())
    except (OSError, ValueError):
        return
    seen = st.setdefault("desktop_seen", [])
    for m in desk.get("messages", []):
        if m.get("id") not in seen:
            seen.append(m["id"])
            notify(st, f"desktop-{m['id']}", f"SLEDGEHAMMER DESKTOP\n{m.get('text', '')[:600]}", now)
    st["desktop_seen"] = seen[-60:]
    if now - desk.get("at", now) > 2 * 3600 and now - st.get("desk_silent_alert", 0) > 12 * 3600:
        st["desk_silent_alert"] = now
        notify(st, "desktop-silent", "🚨 SLEDGEHAMMER DESKTOP SILENT\nNo desktop pipeline status for "
                                     f"{(now - desk['at']) / 3600:.1f} h (asleep, offline or logged out?)\n"
                                     "Owner action: check the desktop is on and logged in", now)


def run_exports_job():
    """Separate timer/state so a 30-minute export never pauses monitoring."""
    now = time.time()
    st = load_state(EXPORT_STATE)
    retry_dropped(st, now)
    free = shutil.disk_usage("/").free / 1e9
    try:
        exports(st, now, {"free_gb": free})
    except Exception as exc:                     # noqa: BLE001
        log("exports_failed", error=f"{type(exc).__name__}: {exc}", study=STUDY)
    save_state(st, EXPORT_STATE)
    if STUDY == "r3" and (MASTER_V1_EXPORTS / "registry.json").exists():
        env = dict(os.environ, SLEDGEHAMMER_STUDY="master_v1", SLEDGEHAMMER_EXPORTS=str(MASTER_V1_EXPORTS),
                   SLEDGEHAMMER_REGISTRY_SHA=MASTER_V1_SHA)
        try:
            subprocess.run([sys.executable, str(Path(__file__).resolve()), "exports"], env=env, timeout=3500)
        except (OSError, subprocess.TimeoutExpired) as exc:
            log("exports_failed", error=f"{type(exc).__name__}: {exc}", study="master_v1")


# BIDSHADOW-2 containment (registered study 2026-12-12 00:00Z - 12-14 00:00Z). Its recorder writes SQLite
# synchronously inside the 8770 quote loop (measured on Oracle: p99 30 ms, max 68 ms over 3,600 steps). If 8770's
# state goes stale while the study runs, make the ledger directory read-only: every later write fails fast (3 ms),
# the 8770 hook stops itself after 5 errors and the ledger is preserved. Registered code is never touched.
BS2_DIR = BASE / "scalp" / "bidshadow2"
BS2_WINDOW = ("2026-12-12T00:00:00Z", "2026-12-14T00:00:00Z")
BS2_STALE_S, BS2_STALE_TICKS = 30, 2


def bidshadow2_guard(st, now, fetch=None):
    start, end = (epoch(x) for x in BS2_WINDOW)
    if not start <= now < end + 3600 or not BS2_DIR.is_dir() or not BS2_DIR.stat().st_mode & 0o200:
        return None
    age = None
    try:
        status = fetch() if fetch else json.loads(__import__("urllib.request").request.urlopen(
            "http://127.0.0.1:8770/scalp/api/status", timeout=10).read())
        age = now - epoch(status["generated_at"])
    except Exception:                            # noqa: BLE001 - unreachable counts as stale
        pass
    stale = age is None or age > BS2_STALE_S
    st["bs2_stale_ticks"] = st.get("bs2_stale_ticks", 0) + 1 if stale else 0
    if st["bs2_stale_ticks"] < BS2_STALE_TICKS:
        return False
    os.chmod(BS2_DIR, 0o500)
    log("bidshadow2_contained", state_age=age, ticks=st["bs2_stale_ticks"])
    notify(st, "bidshadow2-contained", "⚠️ SLEDGEHAMMER BIDSHADOW-2 STOPPED\n8770 state was stale on "
                                       f"{st['bs2_stale_ticks']} checks; research recorder contained, ledger "
                                       "preserved\nOwner action: none", now)
    return True


def tick(force_report=False):
    now = time.time()
    st = load_state()
    retry_dropped(st, now)
    info = {"free_gb": 99.0, "level": "OK"}
    for step in ("storage", "health", "bidshadow2", "desktop", "report"):
        try:
            if step == "storage":
                info = storage(st, now)
                st["storage_info"] = info
            elif step == "health":
                ages, problems = health(st, now)
            elif step == "bidshadow2":
                bidshadow2_guard(st, now)
            elif step == "desktop":
                forward_desktop(st, now)
            elif step == "report":
                hour = datetime.fromtimestamp(now, timezone.utc).hour
                if force_report or (hour in REPORT_HOURS_UTC and now - st.get("last_report", 0) > 6 * 3600):
                    report(st, now, info, st.get("ages", {}), st.get("problems", []))
        except Exception as exc:                 # noqa: BLE001 - one failing step never stops the others
            log("step_failed", step=step, error=f"{type(exc).__name__}: {exc}")
    st["last_tick"] = now
    save_state(st)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("tick", "exports", "report", "status"))
    a = ap.parse_args()
    if a.cmd == "exports":
        run_exports_job()
    elif a.cmd == "status":
        print(json.dumps(load_state(), indent=1, default=str)[:6000])
    else:
        tick(force_report=a.cmd == "report")


if __name__ == "__main__":
    sys.exit(main())
