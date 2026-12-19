"""Dependency-aware ROAD90 queue. No orders, network calls, or process launches."""
import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
QUEUE = ROOT / "docs" / "ROAD90_TASKS.json"
STOP = ROOT / ".claude" / "ROAD90_STOP"
CHECKPOINT = ROOT / ".claude" / "state" / "road90_scheduler_checkpoint.json"
STATUSES = {"READY", "IN PROGRESS", "WAITING FOR CI", "WAITING FOR CODEX",
            "WAITING FOR DATA", "WAITING FOR OWNER", "WAITING FOR TEST", "COMPLETED"}
WAITING = STATUSES - {"READY", "IN PROGRESS", "COMPLETED"}


def validate(tasks):
    if not isinstance(tasks, list):
        raise ValueError("tasks must be a list")
    by_id = {}
    for task in tasks:
        ident = task["id"]
        if not isinstance(ident, str) or not ident or ident in by_id:
            raise ValueError("invalid or duplicate task id: " + str(ident))
        if task["status"] not in STATUSES or task["owner"] not in {"CLAUDE", "CODEX", "OWNER"}:
            raise ValueError("invalid task status or owner: " + ident)
        if not isinstance(task["priority"], int) or not isinstance(task["depends_on"], list):
            raise ValueError("invalid priority or dependencies: " + ident)
        if task["status"] == "COMPLETED" and not task.get("evidence"):
            raise ValueError("completed task needs evidence: " + ident)
        by_id[ident] = task
    visiting, done = set(), set()
    def visit(ident):
        if ident in visiting:
            raise ValueError("dependency cycle: " + ident)
        if ident in done:
            return
        if ident not in by_id:
            raise ValueError("unknown dependency: " + ident)
        visiting.add(ident)
        for dep in by_id[ident]["depends_on"]:
            visit(dep)
        visiting.remove(ident)
        done.add(ident)
    for ident in by_id:
        visit(ident)
    return by_id


def plan(tasks, owner="CLAUDE", now=None):
    by_id = validate(tasks)
    now = time.time() if now is None else now
    ready, waiting, blocked = [], [], []
    for task in tasks:
        if task["status"] == "COMPLETED":
            continue
        if task["owner"] != owner or task["status"] in WAITING or task.get("data_dependent"):
            # data_dependent tasks wait for eligible data and must not monopolize the ready slot (90194)
            waiting.append(task)
        elif any(by_id[d]["status"] != "COMPLETED" for d in task["depends_on"]):
            blocked.append(task)
        else:
            ready.append(task)
    key = lambda t: (t["priority"], t["id"])
    ready.sort(key=key)
    # A due recheck is informational only; it never displaces runnable work.
    due = sorted([t for t in waiting if t["owner"] == owner
                  and t["status"] in {"WAITING FOR CI", "WAITING FOR TEST"}
                  and all(by_id[d]["status"] == "COMPLETED" for d in t["depends_on"])
                  and t.get("next_check_at", 0) <= now], key=key)
    return {"ready": ready, "waiting": waiting, "blocked": blocked, "due": due}


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["plan", "due", "hook", "record-check"])
    parser.add_argument("--id")
    parser.add_argument("--interval", type=int, default=900)
    parser.add_argument("--evidence")
    args = parser.parse_args(argv)
    if STOP.exists():
        return 0
    try:
        document = json.loads(QUEUE.read_text(encoding="utf-8"))
        tasks = document["tasks"]
        result = plan(tasks)
        if args.mode == "record-check":
            if not args.id or not args.evidence or not 300 <= args.interval <= 3600:
                raise ValueError("record-check requires --id, --evidence and interval 300..3600")
            item = validate(tasks).get(args.id)
            if item is None or not any(t["id"] == args.id for t in result["due"]):
                raise ValueError("only a due Claude-owned CI/test task with satisfied dependencies may record a check")
            item["last_checked_at"] = time.time()
            item["next_check_at"] = item["last_checked_at"] + args.interval
            item["last_check_evidence"] = args.evidence
            atomic_json(QUEUE, document)
            return 0
        if args.mode == "due":
            print(json.dumps(result["due"], indent=2))
            return 0
        if args.mode == "plan":
            print(json.dumps(result, indent=2))
            return 0
        payload = json.loads(sys.stdin.read() or "{}")
        atomic_json(CHECKPOINT, {"utc_epoch": time.time(), "next_ready": result["ready"][:1],
                                "ready_ids": [t["id"] for t in result["ready"]],
                                "waiting_ids": [t["id"] for t in result["waiting"]],
                                "blocked_ids": [t["id"] for t in result["blocked"]]})
        # Respect native re-entry protection; checkpoint rather than looping.
        if payload.get("stop_hook_active") or not result["ready"]:
            return 0
        task = result["ready"][0]
        print(json.dumps({"decision": "block", "reason":
            "ROAD90 next READY task: " + task["id"] + " " + task["title"] +
            ". Continue authorized work; checkpoint at platform limits."}))
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print("ROAD90 scheduler error; inspect queue before continuing: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
