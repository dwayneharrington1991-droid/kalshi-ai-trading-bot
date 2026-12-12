# Project instructions (ROAD TO 90 research worktree)

## Standing research restrictions
- Research only. No automatic trading, no order placement, cancellation or modification.
- No production deployment through research pull requests; no production configuration changes.
- Keep experimental BUY alerts paused. No unvalidated actionable BUY activation.
- Do not contaminate protected studies: BIDSHADOW-2 and MASTER v1 must stay untouched.
- Do not fabricate predictions, accuracy, features or training results. Never substitute synthetic output for market evidence.
- No additional spending. No heavy training on Oracle. No credential exposure (never print key material).
- Do not delete unique research data. Do not restart Windows.

## Execution queue
- The authoritative queue is docs/ROAD_TO_90_EXECUTION.md. Work the READY TO EXECUTE items in order.
- After each item: implement, test, verify, update the queue status, commit and push verified changes to the research branch, then take the next item.
- A status report is not a stopping point. Stop only when no READY item remains, or when a real blocker is recorded in the queue.
- Mark an item VERIFIED COMPLETE only with test or measurement evidence.

## Stop gate
- .claude/hooks/road90_stop_gate.py blocks a normal stop while READY items remain, with a retry bound of 40.
- Emergency stop: create .claude/ROAD90_STOP. Remove it to resume.
- The gate never grants permissions. Permission prompts still apply.
