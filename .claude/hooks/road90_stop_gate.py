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
  - WAITING FOR EXTERNAL RESULT: a subtask tagged
        [WAITING FOR EXTERNAL RESULT: <named external job, >=10 chars>; interval=<seconds>s]
    does NOT block while its recheck interval has not elapsed (default 900 s, clamped to 300..3600 s).
    When the interval has elapsed it is checked ONCE: the gate records the time, asks for one bounded
    check, and then stays quiet for another interval. Other executable subtasks always come first.
    Waiting items are never reported as blocked or complete; they stay open until checked off.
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
WAITING_STATE = STATE / "road90_waiting.json"
LOG = STATE / "road90_gate.log"
MAX_CONTINUATIONS = 40  # hard bound per streak of blocked stops


def log(line: str) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


EXCLUSION = re.compile(r"\[(AWAITING DATA|BLOCKED): ([^\]]{10,})\]")
SUBTASK = re.compile(r"^\s*- \[ \] (.+)$")
WAITING = re.compile(r"\[WAITING FOR EXTERNAL RESULT: ([^\];]{10,})(?:; interval=(\d+)s)?\]")
DEFAULT_INTERVAL_S = 900
MIN_INTERVAL_S = 300
MAX_INTERVAL_S = 3600


STABLE_ID = re.compile(r"\[(R90-\d{3})\]")


def _key(text: str) -> str:
    """Waiting-state key. A stable item ID ([R90-nnn]) keys the item, so editing its status text cannot reset its
    recheck interval. Items without an ID fall back to a hash of the full text."""
    m = STABLE_ID.search(text)
    if m:
        return m.group(1)
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _interval(m) -> int:
    raw = m.group(2)
    value = int(raw) if raw else DEFAULT_INTERVAL_S
    return max(MIN_INTERVAL_S, min(MAX_INTERVAL_S, value))


def classify(now: float, waiting_state: dict) -> tuple:
    """Return (ready, due_waiting, pending_waiting).
    ready: executable unchecked subtasks (not excluded, not waiting). Always scheduled first.
    due_waiting: WAITING items whose recheck interval has elapsed (or never checked) -> one bounded check.
    pending_waiting: WAITING items still inside their interval -> never block."""
    if not QUEUE.exists():
        return [], [], []
    ready, due, pending = [], [], []
    for line in QUEUE.read_text(encoding="utf-8").splitlines():
        m = SUBTASK.match(line)
        if not m:
            continue
        text = m.group(1).strip()
        w = WAITING.search(text)
        if w:
            last = waiting_state.get(_key(text))
            if last is None or now - last >= _interval(w):
                due.append(text)
            else:
                pending.append(text)
            continue
        if EXCLUSION.search(text):
            continue
        ready.append(text)
    return ready, due, pending


def ready_items() -> list:
    """Unchecked executable subtasks that are NOT excluded by a named AWAITING DATA or BLOCKED tag.
    Header labels are ignored; only checkbox subtasks count as executable work.
    WAITING items are excluded here (they are handled by classify)."""
    ready, _due, _pending = classify(0.0, {})
    return ready


def read_waiting() -> dict:
    try:
        return json.loads(WAITING_STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_waiting(state: dict) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    WAITING_STATE.write_text(json.dumps(state, indent=1), encoding="utf-8")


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

    if payload.get("stop_hook_active") is True:
        # Re-entry after a block in this same turn: never block the same turn twice (90271).
        log("allow: stop_hook_active already set; not re-blocking this turn")
        return 0

    import time
    now = time.time()
    waiting = read_waiting()
    ready, due, pending = classify(now, waiting)

    if not ready and not due:
        write_count(0)
        if pending:
            log(f"allow: {len(pending)} WAITING item(s) inside their recheck interval; no executable work")
        else:
            log("allow: no unchecked executable subtasks")
        return 0

    count = read_count()
    if count >= MAX_CONTINUATIONS:
        log(f"allow: retry bound reached ({count}); {len(ready) + len(due)} subtasks remain")
        write_count(0)
        return 0

    write_count(count + 1)
    if ready:
        log(f"block #{count + 1}: {len(ready)} executable; {len(due)} waiting due; {len(pending)} waiting pending; "
            f"stop_hook_active={payload.get('stop_hook_active')}")
        reason = (
            "ROAD TO 90 queue has unchecked executable subtasks. Continue with the next one in "
            "docs/ROAD_TO_90_EXECUTION.md: implement, test, check the box only with evidence, and continue. "
            f"Next: {ready[0][:160]}"
        )
    else:
        # only due WAITING items remain: one bounded check, then quiet for their interval
        for text in due:
            waiting[_key(text)] = now
        write_waiting(waiting)
        log(f"block #{count + 1}: waiting check due for {len(due)} item(s); {len(pending)} pending")
        reason = (
            "WAITING FOR EXTERNAL RESULT: check the external job once (bounded), record its result in the "
            f"queue or keep it waiting, and advance other work. Check: {due[0][:160]}"
        )
    print(json.dumps({"decision": "block", "reason": reason}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
