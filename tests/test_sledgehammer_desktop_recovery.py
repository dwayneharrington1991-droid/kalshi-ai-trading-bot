from copy import deepcopy
from pathlib import Path
import shutil
import sys

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import sledgehammer_desktop_recovery as recovery  # noqa: E402


@pytest.fixture
def desktop(tmp_path):
    rel = Path("research_artifacts/cohorts/sledgehammer-cohort-20261208-r3.json")
    registry = tmp_path / "repo" / rel
    registry.parent.mkdir(parents=True)
    shutil.copyfile(REPO / rel, registry)
    sample = {
        "research_path": r"C:\Users\owner\kalshi-bot-dev\research_r3",
        "disk_free_bytes": 5_000_000_000,
        "available_bytes": 1_000_000_000,
        "committed_bytes": 20_000_000_000,
        "commit_limit_bytes": 24_000_000_000,
        "pagefiles": [{"volume": "C:\\", "allocated_mib": 17000}],
        "task": {"state": "Ready", "logon": "Interactive", "actions": [{
            "execute": str(tmp_path / "venv" / "Scripts" / "pythonw.exe"),
            "arguments": f'"{tmp_path / "repo" / "scripts" / "sledgehammer_desktop.py"}" tick',
        }]},
    }
    return tmp_path, sample


def test_readonly_default_and_duplicate_protection(desktop):
    root, sample = desktop
    called = []

    def forbidden(*args, **kwargs):
        called.append(args)
        raise AssertionError("must not start a task")

    args = {"root": root, "observe": lambda _: deepcopy(sample), "now": lambda: 0, "command": forbidden}
    assert recovery.recover(**args)["status"] == "READY_FOR_EXISTING_TASK"
    sample["task"]["state"] = "Running"
    assert recovery.recover(resume=True, **args)["status"] == "ALREADY_RUNNING"
    assert called == []


@pytest.mark.parametrize(("fields", "reason"), [
    ({"disk_free_bytes": 2_999_999_999}, "WAITING_FOR_DISK"),
    ({"available_bytes": 599_999_999}, "WAITING_FOR_PHYSICAL_RAM"),
    ({"commit_limit_bytes": 20_599_999_999}, "WAITING_FOR_COMMIT_HEADROOM"),
])
def test_rejects_each_resource_limit(desktop, fields, reason):
    root, sample = desktop
    sample.update(fields)
    result = recovery.recover(root=root, resume=True, observe=lambda _: deepcopy(sample), now=lambda: 0,
                              command=lambda *a, **k: pytest.fail("must remain blocked"))
    assert result["status"] == "BLOCKED"
    assert result["hold_reasons"] == [reason]


def test_polling_requests_the_verified_existing_task_once_after_pressure_clears(desktop):
    root, sample = desktop
    low = {**sample, "disk_free_bytes": 1_000_000_000}
    observations = iter((low, sample))
    calls, sleeps = [], []

    def start(program, *, expected):
        assert program == recovery.START
        assert expected == {**sample["task"]["actions"][0], "logon": "Interactive"}
        calls.append(expected)
        return "START_REQUESTED"

    result = recovery.recover(root=root, resume=True, wait_minutes=1, observe=lambda _: deepcopy(next(observations)),
                              now=lambda: 0, monotonic=lambda: 10, pause=sleeps.append, command=start)
    assert result["status"] == "START_REQUESTED"
    assert len(calls) == 1 and sleeps == [30]


def test_freeze_deadline_and_altered_task_fail_closed(desktop):
    root, sample = desktop
    args = {"root": root, "resume": True, "observe": lambda _: deepcopy(sample),
            "command": lambda *a, **k: pytest.fail("must remain blocked")}
    cutoff = recovery.desktop.epoch("2026-12-10T10:00:00Z")
    assert recovery.recover(now=lambda: cutoff, **args)["hold_reasons"] == ["REGISTERED_FREEZE_CLOSED"]
    sample["task"]["actions"][0]["arguments"] += " --unexpected"
    assert recovery.recover(now=lambda: cutoff - 1, **args)["hold_reasons"] == ["UNVERIFIED_TASK_ACTION"]


def test_pagefile_delta_counts_only_the_affected_volume(desktop):
    _, before = desktop
    after = deepcopy(before)
    after["disk_free_bytes"] -= 4 * 1024 ** 3
    after["pagefiles"][0]["allocated_mib"] += 1024
    after["pagefiles"].append({"volume": "D:\\", "allocated_mib": 8192})
    stats = recovery.delta(before, after)
    assert stats["pagefile_allocation_change_bytes"] == 1024 ** 3
    assert stats["unattributed_disk_loss_change_bytes"] == 3 * 1024 ** 3


def test_tampered_registry_refuses_to_measure_or_dispatch(desktop):
    root, _ = desktop
    (root / "repo" / "research_artifacts" / "cohorts" / "sledgehammer-cohort-20261208-r3.json").write_text("{}")
    with pytest.raises(ValueError, match="pinned r3"):
        recovery.recover(root=root, resume=True, observe=lambda _: pytest.fail("must refuse before reading counters"))
