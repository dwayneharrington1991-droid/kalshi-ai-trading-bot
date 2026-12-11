"""Read desktop resource counters and optionally resume the existing registered task once."""
import argparse
import hashlib
from datetime import datetime, timezone
import json
import ntpath
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

import sledgehammer_desktop as desktop


TASK = "SledgehammerDesktop"
R3_PIN = "63e32d7379bb0cf06b84f7f4bbba5b7c114e656d98995b073211ee7668ef47eb"
FREEZE_RAM_BYTES = int(dict(desktop.JOB_MEM_GB)["freeze-"] * 1e9)
ACTIONS = r"""
$t = Get-ScheduledTask -TaskName 'SledgehammerDesktop' -TaskPath '\'
$actions = @($t.Actions | ForEach-Object {
    [ordered]@{ execute = [string]$_.Execute; arguments = [string]$_.Arguments }
})
"""
MEASURE = ACTIONS + r"""
$m = Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory -ErrorAction Stop
$p = @(Get-CimInstance Win32_PageFileUsage -ErrorAction Stop | ForEach-Object {
    [ordered]@{ volume = [System.IO.Path]::GetPathRoot($_.Name); allocated_mib = [long]$_.AllocatedBaseSize;
                used_mib = [long]$_.CurrentUsage }
})
$top = @(Get-Process | Group-Object ProcessName | ForEach-Object {
    [ordered]@{ name = $_.Name; count = $_.Count;
                private_bytes = [long](($_.Group | Measure-Object PrivateMemorySize64 -Sum).Sum) }
} | Sort-Object { $_.private_bytes } -Descending | Select-Object -First 8)
[ordered]@{
    available_bytes = [long]$m.AvailableBytes; committed_bytes = [long]$m.CommittedBytes;
    commit_limit_bytes = [long]$m.CommitLimit; pagefiles = $p; top_private_memory = $top;
    task = [ordered]@{ state = [string]$t.State; logon = [string]$t.Principal.LogonType; actions = $actions }
} | ConvertTo-Json -Depth 6 -Compress
"""
START = ACTIONS + r"""
$expect = $env:SLEDGEHAMMER_RECOVERY_ACTION | ConvertFrom-Json
if ($t.State -eq 'Running') { 'ALREADY_RUNNING'; exit 0 }
if ($t.State -ne 'Ready' -or [string]$t.Principal.LogonType -ne $expect.logon -or
    $actions.Count -ne 1 -or $actions[0].execute -ne $expect.execute -or
    $actions[0].arguments -ne $expect.arguments) { throw 'Scheduled task no longer matches the verified action.' }
Start-ScheduledTask -InputObject $t
'START_REQUESTED'
"""


def powershell(program, *, expected=None):
    if os.name != "nt":
        raise RuntimeError("desktop counters and Task Scheduler require Windows")
    exe = Path(os.environ["SystemRoot"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    env = os.environ.copy()
    if expected is not None:
        env["SLEDGEHAMMER_RECOVERY_ACTION"] = json.dumps(expected)
    result = subprocess.run([str(exe), "-NoProfile", "-NonInteractive", "-Command",
                             "$ErrorActionPreference = 'Stop'; [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); "
                             + program],
                            encoding="utf-8", capture_output=True, timeout=30, env=env, check=True)
    return result.stdout.strip()


def recovery_gates(sample, *, script, interpreter, cutoff, now):
    task = sample["task"]
    actions = task["actions"]
    result = []
    if now >= cutoff:
        result.append("REGISTERED_FREEZE_CLOSED")
    if sample["disk_free_bytes"] < desktop.MIN_FREE_GB * 1e9:
        result.append("WAITING_FOR_DISK")
    if sample["available_bytes"] < FREEZE_RAM_BYTES:
        result.append("WAITING_FOR_PHYSICAL_RAM")
    if sample["commit_limit_bytes"] - sample["committed_bytes"] < FREEZE_RAM_BYTES:
        result.append("WAITING_FOR_COMMIT_HEADROOM")
    if task["state"] not in ("Ready", "Running"):
        result.append("TASK_NOT_READY")
    if task["logon"] not in ("Interactive", "InteractiveToken"):
        result.append("UNVERIFIED_TASK_LOGON")
    normalized = ntpath.normcase(ntpath.normpath(script))
    args_pattern = r'^\s*(?:"([^"]+)"|([^\s"]+))\s+tick\s*$'
    args = re.fullmatch(args_pattern, actions[0]["arguments"], re.IGNORECASE) if len(actions) == 1 else None
    if (args is None or ntpath.normcase(ntpath.normpath(args[1] or args[2])) != normalized
            or ntpath.normcase(ntpath.normpath(actions[0]["execute"])) not in {
                ntpath.normcase(ntpath.normpath(interpreter)),
                ntpath.normcase(ntpath.normpath(ntpath.join(ntpath.dirname(interpreter), "pythonw.exe"))),
            }):
        result.append("UNVERIFIED_TASK_ACTION")
    return result


def measure(data):
    result = json.loads(powershell(MEASURE))
    result["at"] = datetime.now(timezone.utc).isoformat()
    result["research_path"] = str(data)
    result["disk_free_bytes"] = shutil.disk_usage(data if data.exists() else data.parent).free
    result["fit_receipt_present"] = (data / "fit" / "VERIFIED").is_file()
    result["calibration_receipt_present"] = (data / "calibration" / "VERIFIED").is_file()
    return result


def pagefile_bytes(sample):
    return sum(int(p["allocated_mib"]) * 1024 ** 2 for p in sample["pagefiles"]
               if ntpath.normcase(p["volume"]) == ntpath.normcase(ntpath.splitdrive(sample["research_path"])[0] + "\\"))


def delta(previous, current):
    if ntpath.normcase(previous["research_path"]) != ntpath.normcase(current["research_path"]):
        raise ValueError("resource samples refer to different research paths")
    disk_change = current["disk_free_bytes"] - previous["disk_free_bytes"]
    pagefile_change = pagefile_bytes(current) - pagefile_bytes(previous)
    return {"free_disk_change_bytes": disk_change, "pagefile_allocation_change_bytes": pagefile_change,
            "unattributed_disk_loss_change_bytes": -disk_change - pagefile_change}


def recover(*, root=desktop.ROOT, resume=False, wait_minutes=0, before=None, observe=measure, command=powershell,
            now=time.time, monotonic=time.monotonic, pause=time.sleep):
    repo = root / "repo"
    data = Path(os.environ.get("SLEDGEHAMMER_DATA", root / "research_r3"))
    registry = repo / "research_artifacts" / "cohorts" / "sledgehammer-cohort-20261208-r3.json"
    raw = registry.read_bytes()
    if desktop.REGISTRY_SHA != R3_PIN or hashlib.sha256(raw).hexdigest() != R3_PIN:
        raise ValueError("recovery helper is scoped to the pinned r3 registry")
    cutoff = desktop.epoch(json.loads(raw)["windows"]["prospective"][0])
    stop = monotonic() + wait_minutes * 60
    while True:
        sample = observe(data)
        task = sample["task"]
        flags = recovery_gates(sample, script=str(repo / "scripts" / "sledgehammer_desktop.py"),
                               interpreter=str(root / "venv" / "Scripts" / "python.exe"), cutoff=cutoff, now=now())
        sample["freeze_cutoff"] = datetime.fromtimestamp(cutoff, timezone.utc).isoformat()
        sample["hold_reasons"] = flags
        if before is not None:
            sample["change_since_previous_sample"] = delta(before, sample)
        if not flags:
            if task["state"] == "Running":
                sample["status"] = "ALREADY_RUNNING"
            elif resume:
                expected = {**task["actions"][0], "logon": task["logon"]}
                outcome = command(START, expected=expected)
                if outcome not in ("START_REQUESTED", "ALREADY_RUNNING"):
                    raise RuntimeError("unverified Task Scheduler response")
                sample["status"] = outcome
            else:
                sample["status"] = "READY_FOR_EXISTING_TASK"
            return sample
        left = stop - monotonic()
        if not resume or left <= 0 or any(flag in flags for flag in
                                              ("REGISTERED_FREEZE_CLOSED", "UNVERIFIED_TASK_ACTION", "UNVERIFIED_TASK_LOGON")):
            sample["status"] = "BLOCKED"
            return sample
        pause(min(30, left))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--desktop-root", type=Path, default=desktop.ROOT, help="existing desktop automation directory")
    parser.add_argument("--resume", action="store_true", help="request one run of the verified existing task if safe")
    parser.add_argument("--wait-minutes", type=int, choices=range(61), metavar="0–60", default=0)
    parser.add_argument("--compare", type=Path, help="previous locally saved JSON resource sample")
    args = parser.parse_args()
    if args.wait_minutes and not args.resume:
        parser.error("--wait-minutes requires --resume")
    try:
        before = json.loads(args.compare.read_text(encoding="utf-8-sig")) if args.compare else None
        result = recover(root=args.desktop_root.resolve(strict=True), resume=args.resume, wait_minutes=args.wait_minutes,
                         before=before)
        print(json.dumps(result, indent=2))
    except (KeyError, OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))
    return 2 if args.resume and result["status"] == "BLOCKED" else 0


if __name__ == "__main__":
    raise SystemExit(main())
