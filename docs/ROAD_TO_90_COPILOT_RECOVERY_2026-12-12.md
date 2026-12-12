# ROAD TO 90 Copilot recovery checkpoint — 2026-12-12

## Recovery scope and integrity

This checkpoint recovers the prior Copilot verification session and records fresh checks from the current workspace. It does not claim model training, forecast accuracy, profitability, a production change, or live execution.

The latest detailed predecessor directive recovered from session history has **22 numbered assignments**, not 24. A search of the available session history and SLEDGEHAMMER handoff documents did not locate a distinct 24-item directive. Do not treat the missing two items as recovered. The current roadmap, evidence matrix, and approved/historical handoffs are in:

- [SLEDGEHAMMER_MAX_ACCURACY_HANDOFF.md](SLEDGEHAMMER_MAX_ACCURACY_HANDOFF.md)
- [SLEDGEHAMMER_ROAD_TO_90_PROPOSALS.md](SLEDGEHAMMER_ROAD_TO_90_PROPOSALS.md)
- [SLEDGEHAMMER1_CODEX_HANDOFF.md](SLEDGEHAMMER1_CODEX_HANDOFF.md)
- [SLEDGEHAMMER1_COPILOT_HANDOFF.md](SLEDGEHAMMER1_COPILOT_HANDOFF.md)
- [SLEDGEHAMMER1_EXPANDED_TAKEOVER.md](SLEDGEHAMMER1_EXPANDED_TAKEOVER.md)
- [SLEDGEHAMMER1_JOINT_TEMPORAL_SPRINT.md](SLEDGEHAMMER1_JOINT_TEMPORAL_SPRINT.md)
- [SLEDGEHAMMER1_MASTER_V1_CHECKPOINT.md](SLEDGEHAMMER1_MASTER_V1_CHECKPOINT.md)

The proposal log labels its December 11 entry **proposed only** and requires owner authorization before registration, evaluation, or activation. No proposal was registered or activated here.

## Recovered previous report

The prior session worked on isolated branch `copilot/pr21-independent-verification`, at base/head `0823c1a5cf925a34a3f8c041686ddd47a96872f8`. It left four intended files modified and preserved the unrelated untracked `.oracle-pipeline-work/` directory. It created no commit, push, PR, training run, or production change.

### Completed implementation in the preserved worktree

- Corrected the matched-exit replay's 56–65¢ opportunity filter so 66–70¢ asks cannot inflate that band's denominator.
- Added 210- and 270-second cells to the matched-exit horizon grid.
- Added WAL, a SQLite busy timeout, and bounded lock retry to the paper-only ledger.
- Added regression tests for the entry-band boundary, added horizons, and a transient SQLite lock.

These are research and paper-ledger changes; they do not enable trading or touch protected model artifacts.

### Prior recorded verification

The prior session's final report recorded:

- Focused suite: **49 passed**.
- BIDSHADOW/MASTER subset: **26 passed**.
- PR-focused suite: **33 passed**.
- Full local suite: **2,792 passed, 58 failed, 26 skipped**. Failures were concentrated in Oracle/deployment simulations; the local disk had about 1.7 GiB free, below a 10 GiB deployment gate. The record does not establish that every failure was environmental.
- PR #21 hosted checks on exact head `0823c1a5cf925a34a3f8c041686ddd47a96872f8`: **success** for the test job and secret scan, workflow run `48731586243`.

No mature private 11-engine packets or BIDSHADOW-1/BIDSHADOW-2 receipts were available. The prior report therefore made no out-of-fold or prospective performance claim and could not inspect Oracle CPU, latency, feeds, database locks, or scheduler continuity.

## Fresh verification in this recovery session

- Re-ran:
  `OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 .venv/bin/python -m pytest -q tests/test_paper_trading.py tests/test_research_lower_price_scalps.py tests/test_research_master_coordination.py tests/test_research_bidshadow1_evaluate.py`
  Result: **34 passed in 24.02 s**.
- `git diff --check`: passed.
- `py_compile` on the four modified Python files: passed.
- PR #21 remains open and draft, headed by `0823c1a5cf925a34a3f8c041686ddd47a96872f8`; its exact-SHA test and secret-scan checks are green. This is not a CI result for the uncommitted recovery changes.
- Recovery commit `08dfd9c` was created on `copilot/pr21-independent-verification` and pushed to `origin/copilot/pr21-independent-verification`. It contains the four code/test files and this checkpoint; `.oracle-pipeline-work/` remains untracked and excluded.
- No PR was opened for the recovery branch. GitHub Actions reported **0 workflow runs** for that branch at the time checked, so there is no hosted-CI result for `08dfd9c`. The green hosted results above apply only to PR #21's original exact head.

## Independent research findings and limits

- The 180/210/240/270/300-second matched-exit grid is present in the local uncommitted change. It is an exit replay, not evidence that a forecast beats the market at those horizons.
- The repository handoff reports an exploratory anchored 120-second bid MAE of 12.51¢ versus 13.23¢ persistence over only 13 markets. This is neither a 3–5-minute result nor independently validated here.
- The evidence matrix reports 300-second Chronos-Bolt direction at 53.1% versus 61.7% for momentum on 574 calls; the document describes this as developmental and does not establish net profitability.
- The current SLEDGEHAMMER handoffs say that no fresh eligible private cohort was available for independent assessment. The positive preliminary five-minute development result mentioned in the recovery request was not found with a reproducible dataset, frozen baseline, threshold-selection record, or independent assessment. It remains **unverified**, not confirmed or refuted.
- MASTER v1 and executable-label tooling distinguish heads and require separate phase/provenance receipts. No new calibration or settlement-aware probability performance was measured in this session.
- The checked-in BTC market-engine documentation says the official CF Benchmarks BRTI live index is unavailable; proxy prices are explicitly labeled. Official target distance/drift and cross-source timestamp parity therefore remain unverified for this workspace.
- The proposed independent comparisons still need common decision rows, fresh executable quotes/sizes, explicit fee and delay semantics, valid market-purged chronological splits, and private receipts. No account fills or actual execution evidence were accessed.

## Training/runtime constraint

No heavy training was run. The available container reports 2 CPUs, 4.6 GiB available memory, no swap, and about 1.7 GiB free workspace disk. The Engine C trainer sets two PyTorch threads and uses a fixed eight-epoch, 128-row mini-batch loop. Existing handoffs contain desktop/resource measurements, but those were not reproduced here. Any speed optimization that changes a registered trainer or study fingerprint must be evaluated as a separately authorized study; do not tune against protected cohorts or compete with Claude/Codex workloads.

## Remaining assignments and blockers

1. Recover the exact 24-item master directive and any approved appendices; current evidence yields 22 numbered predecessor tasks, so two requirements remain unidentified.
2. Obtain authorized, checksum-pinned private packets and receipts for independent causal, market-purged evaluation; keep protected cohorts sealed.
3. Independently validate the reported five-minute development result against price/persistence and market-momentum baselines, with frozen threshold selection and separate assessment; do not publish accuracy absent evidence.
4. Verify official target/index inputs, quote/size receipt clocks, fee rounding, manual delays, missed-entry denominators, and after-fee outcomes from the eligible receipts.
5. Verify the 11 engines and MASTER marginal contributions on common out-of-fold rows, including residual correlation, calibration, selective coverage, and leave-one-out ablations.
6. Measure any proposed training-speed change on matched synthetic data and an eligible development cohort without changing registered model behavior or using heavy Oracle training.
7. Obtain Claude-owned sanitized Oracle/runtime evidence for CPU, memory, feed continuity, database locks, latency, and scheduled-task continuity. This workspace has no direct authorized Oracle access.
8. Re-run supported full regression/hosted CI after the recovery changes are committed and pushed; do not interpret the previous full-suite failures as green.

No protected-study contamination, automatic trading, order placement/modification/cancellation, additional spending, deployment, or experimental BUY activation occurred.
