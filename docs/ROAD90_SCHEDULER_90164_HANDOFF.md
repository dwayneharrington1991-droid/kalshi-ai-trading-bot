# ROAD90 scheduler repair — 90164 handoff

## Scope and evidence

Isolated research candidate, not a deployment. The original Markdown queue and legacy hook remain in the branch. The structured queue preserves 178 source checklist rows and adds 20 implementation/integration tasks and eight separate fitting/validation tasks. Legacy status inference is provisional: source rows, including earlier completion claims, are retained as historical evidence, not independently certified. Reconcile the candidate against the latest active worktree before activation. In particular, command 90151 provenance remains unresolved.

The 11 portable scheduler tests passed in an isolated Linux Python environment using copies with Git blob hashes identical to the committed source and test file:
- scheduler: 2568199e85bc0b5ff085e6054fc1f20d989e47a9
- tests: 9f5df5a5f0c2ab7aa374139d8ffd64d21d5224f1

Full repository CI and Windows activation have not been verified.

## Integration

1. Inspect local changes and fetch this research branch; do not reset or overwrite concurrent Claude or Codex work.
2. Reconcile all entries of docs/ROAD90_TASKS.json against the latest Markdown queue and actual evidence. Add missing current work, retain external and protected-data constraints, and use a single queue writer.
3. Run `python -m unittest discover -s tests -p test_road90_scheduler_90164.py -v`.
4. Run `python .claude/hooks/road90_scheduler.py plan` and verify that the first runnable task belongs to Claude, not an external assignment. Confirm that unresolved dependencies cannot be selected.
5. The candidate changes tracked .claude/settings.json. Inspect the actual effective local settings (including .claude/settings.local.json and project/worktree paths). After tests pass, route only the ROAD90 continuation hook to `python "<absolute path to worktree>/.claude/hooks/road90_scheduler.py" hook`; avoid duplicate legacy/new continuation hooks. Preserve every unrelated hook, approval policy and emergency stop. Rollback is restoring the original ROAD90 hook command. Do not change native retry limits.
6. Verify normal hook behavior and stop_hook_active re-entry in a sandbox. The scheduler intentionally permits re-entry to end after writing a checkpoint: it does not guarantee continuous agent execution or bypass platform limits.
7. Work through READY assignments. IN PROGRESS tasks are resumable. A dependency is satisfied only by a COMPLETED task carrying evidence. Keep the original Markdown as a preserved historical record and reconcile new changes into the structured queue.
8. Separate external checks: `python .claude/hooks/road90_scheduler.py due` lists due CI/test checks with satisfied dependencies. Perform each permitted bounded check outside the hook. To record a still-pending result, use `python .claude/hooks/road90_scheduler.py record-check --id R90-101 --interval 900 --evidence "observed run id and status"`. The tool records a next-check deadline, not completion. A separate approved orchestrator or interactive worker must invoke the due command; this patch does not create a Windows scheduled task or automatically query GitHub.
9. Resume from .claude/state/road90_scheduler_checkpoint.json when native platform limits require ending a turn. Do not start duplicate workers.

## Safety

No orders, production deployment, secrets, network requests or process launches are performed by the scheduler. Preserve protected study windows and all existing data and prediction eligibility gates. Actual model training, predictive integration and operational validation remain separate unfinished assignments. Nothing here asserts profitable or accurate forecasts.
