"""Stop hook for ROAD TO 90 continuous execution.

Blocks a normal turn end while docs/ROAD_TO_90_EXECUTION.md has unchecked subtasks (`- [ ]`) that are not
excluded by a named [AWAITING DATA: ...] or [BLOCKED: ...] tag. Header labels are ignored.
It does NOT grant or bypass any permission; it only decides whether the turn may end.

Protections:
  - Emergency stop: create .claude/ROAD90_STOP (any content) and the gate allows stopping.
  - Bounded retries: after MAX_CONTINUATIONS blocks in a row, the gate allows stopping and logs why.
  - Exclusions: only subtasks carrying a named [AWAITING DATA: ...] or [BLOCKED: ...] tag are excluded.
  - Re-entry: when the harness reports stop_hook_active, the count still increases, so loops stay bounded.
  - The counter resets when no READY item remains, so a later task gets a fresh budget.
"""
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
QUEUE = ROOT / "docs" / "ROAD_TO_90_EXECUTION.md"
EMERGENCY_STOP = ROOT / ".claude" / "ROAD90_STOP"
STATE = ROOT / ".claude" / "state"
COUNTER = STATE / "road90_gate_count.txt"
LOG = STATE / "road90_gate.log"
MAX_CONTINUATIONS = 40  # hard bound per streak of blocked stops


def log(line: str) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


EXCLUSION = re.compile(r"\[(AWAITING DATA|BLOCKED): ([^\]]{10,})\]")
SUBTASK = re.compile(r"^\s*- \[ \] (.+)$")


def ready_items() -> list:
    """Unchecked subtasks that are NOT excluded by a named AWAITING DATA or BLOCKED tag.
    Header labels are ignored; only checkbox subtasks count as executable work."""
    if not QUEUE.exists():
        return []
    items = []
    for line in QUEUE.read_text(encoding="utf-8").splitlines():
        m = SUBTASK.match(line)
        if not m:
            continue
        text = m.group(1)
        if EXCLUSION.search(text):
            continue
        items.append(text.strip())
    return items


def read_count() -> int:
    try:
        return int(COUNTER.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0


def write_count(n: int) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    COUNTER.write_text(str(n), encoding="utf-8")


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        payload = {}

    if EMERGENCY_STOP.exists():
        log("allow: emergency stop file present")
        return 0

    items = ready_items()
    if not items:
        write_count(0)
        log("allow: no unchecked executable subtasks")
        return 0

    count = read_count()
    if count >= MAX_CONTINUATIONS:
        log(f"allow: retry bound reached ({count}); {len(items)} unchecked subtasks remain")
        write_count(0)
        return 0

    write_count(count + 1)
    log(f"block #{count + 1}: {len(items)} unchecked subtasks; stop_hook_active={payload.get('stop_hook_active')}")
    reason = (
        "ROAD TO 90 queue has unchecked executable subtasks. Continue with the next one in "
        "docs/ROAD_TO_90_EXECUTION.md: implement, test, check the box only with evidence, and continue. "
        f"Next: {items[0][:160]}"
    )
    print(json.dumps({"decision": "block", "reason": reason}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
