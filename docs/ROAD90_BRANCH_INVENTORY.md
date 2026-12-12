# Codex and Copilot branch inventory (ROAD TO 90 gate item)

Collected 2026-12-11 from `git fetch --all` and `git branch -r`. Scope: all remote branches whose names contain
`codex`, `copilot` or `claude/integrate-codex`. Reference branch: `origin/integrate/road90-codex-chain`.

Method and limits:
- "ABSORBED" = the branch tip is an ancestor of the integration branch (its commits are already in it).
- "NOT_IN_INTEGRATE" = the branch has N commits not reachable from the integration branch. This is a git-ancestry fact.
  It does NOT prove the assignment is unfinished: work may have been re-done under different commits.
- PR state was NOT checked: the GitHub CLI (`gh`) is not installed on this machine, so open, closed and merged PRs are unknown.
- Nothing was merged, rebased, deleted or modified.

## Not absorbed (17): candidate unfinished assignments

| Last commit | Branch | Unique commits | Last commit subject |
|---|---|---|---|
| 3c4549d | origin/codex/scalp-2to5m-research-20261130 | 4 | Show live 2/3/4/5-minute Kalshi contract forecasts on Smart Scalp dashboard |
| 588e7b7 | origin/codex/opening-evidence-validation | 4 | Document private audit and research integration handoff |
| 58b9661 | origin/codex/phase5-final-verification | 3 | Verify job SHA checks across all client phases |
| 8cc5b0a | origin/codex/kxbtc15m-signals-display | 3 | Complete experimental AI preview statuses and add Oracle restore rehearsal |
| 1e7b480 | origin/copilot/pr21-independent-verification | 2 | Update recovery checkpoint with push status |
| e72ae32 | origin/codex/r3-export-feed-isolation | 2 | Use portable process and child CPU measurements |
| 0426dac | origin/codex/r3-desktop-resource-recovery | 2 | Prepare a safe Windows resource probe and registered task recovery |
| 7088631 | origin/codex/opening-sequence-research | 2 | Add causal opening sequence and independent ensemble research |
| d35340f | origin/codex/first6-price-research | 2 | Export independently verified raw order flow for separate research cohorts |
| 889dcc9 | origin/codex/claude-combined-preview | 2 | Reconcile premium two-field opening terminal |
| ff98c19 | origin/codex/8768-journal-memo-parity | 2 | Scope 8768 readiness caches to immutable journal identities |
| e6bf1f0 | origin/copilot/sledgehammer-integration-20261205 | 16 | Record published integration handoff |
| 9ac6409 | origin/copilot/sledgehammer1-parallel-intelligence | 13 | Finalize published recovery handoff status |
| 7c4c545 | origin/codex/sledgehammer-six-day-readiness | 10 | Keep standalone BIDSHADOW snapshot tests importable |
| 9a72abe | origin/codex/phase5-accuracy-validation | 1 | Add Phase 5 accuracy validation evidence |
| 3f93c81 | origin/codex/phase3-independent-ai-research | 1 | Harden independent opening intelligence audit |
| 7691bb5 | origin/codex/accuracy-stability-assist | 1 | Validate order-flow research and reconcile PR 5 with its base |

## Absorbed (33): tips already contained in the integration branch

- origin/claude/integrate-codex-audit-dashboard (tip a0fd7fc)
- origin/codex/ai-intelligence-independent-audit (tip e02033e)
- origin/codex/first6-accuracy-recovery (tip c70e68e)
- origin/codex/five-line-dashboard-review (tip 45290df)
- origin/codex/kxbtc15m-live-strategy (tip 12ceefe)
- origin/codex/last-two-minute-flip-research (tip f96cfed)
- origin/codex/opening-gap-repair (tip 7ba1763)
- origin/codex/opening-reset-repair (tip 32fb699)
- origin/codex/oracle-opening-hold-repair (tip 8e4c701)
- origin/codex/order-flow-research-followup (tip e592d87)
- origin/codex/order-reconciliation-safety (tip 2d81857)
- origin/codex/phase4-accuracy-verification (tip e3f778b)
- origin/codex/phase4-integration-safety-review (tip 8dbd321)
- origin/codex/phase5-opening-safety-review (tip cf61cac)
- origin/codex/preview-8768-candle-audit (tip 3251994)
- origin/codex/road90-anticipatory-targets (tip ccd6d6c)
- origin/codex/road90-executable-breakthrough (tip ab6ff3f)
- origin/codex/road90-executable-coordination (tip f13e30e)
- origin/codex/sledgehammer-desktop-verification (tip cf04cd5)
- origin/codex/sledgehammer-expanded-takeover (tip 9137409)
- origin/codex/sledgehammer-joint-bid-research (tip 57a3e86)
- origin/codex/sledgehammer-joint-temporal (tip 6e88847)
- origin/codex/sledgehammer-master-v1-intake (tip a9e4ec7)
- origin/codex/sledgehammer-matched-coordination (tip 0823c1a)
- origin/codex/sledgehammer-resource-recovery (tip 9e74a4c)
- origin/codex/sledgehammer-scalp-economics (tip d5a9389)
- origin/codex/smart-scalp-horizon-forecast (tip 57f0225)
- origin/codex/smart-scalp-independent-validation (tip 7ecc2b1)
- origin/codex/urgent-preview-ai-repair (tip ea2551e)
- origin/copilot/bidshadow-v2-durable-recorder (tip 8db9950)
- origin/copilot/cross-exchange-source-export-audit (tip 361fa9c)
- origin/copilot/sledgehammer-history-benchmark-optimization (tip 7856bf4)
- origin/copilot/sledgehammer-recovery-20261206 (tip 08a0324)

## PR state for the 17 not-absorbed branches (GitHub CLI, 2026-12-12; 26 PRs in the repository in total)

| Branch | PR | PR state | PR title |
|---|---|---|---|
| codex/accuracy-stability-assist | #5 | MERGED (merged) draft | Verify spot order flow and repair signal validation |
| codex/phase3-independent-ai-research | none | no PR | - |
| codex/phase5-accuracy-validation | none | no PR | - |
| codex/sledgehammer-six-day-readiness | #18 | OPEN draft | Isolate shadow recording and finish the six-day research backlog |
| copilot/sledgehammer1-parallel-intelligence | none | no PR | - |
| copilot/sledgehammer-integration-20261205 | none | no PR | - |
| codex/8768-journal-memo-parity | none | no PR | - |
| codex/claude-combined-preview | none | no PR | - |
| codex/first6-price-research | none | no PR | - |
| codex/opening-sequence-research | none | no PR | - |
| codex/r3-desktop-resource-recovery | #20 | OPEN draft | Prepare r3 Windows disk recovery and safe task resumption |
| codex/r3-export-feed-isolation | #19 | OPEN draft | Prioritize live services over r3 exports and verify feed recovery |
| copilot/pr21-independent-verification | none | no PR | - |
| codex/kxbtc15m-signals-display | #2 | OPEN | Repair BTC signal feed and shadow validation |
| codex/phase5-final-verification | none | no PR | - |
| codex/opening-evidence-validation | none | no PR | - |
| codex/scalp-2to5m-research-20261130 | #6 | OPEN draft | Draft: live 2â€“5 minute contract direction view (unvalidated baseline, no order |

## Read-only classification snapshot (R90-131)
Method: `git fetch origin`; for each remote branch, `git merge-base origin/main` then `git diff --name-only` (no checkout,
no merge, no push). "production_paths" counts changed files under src/, deploy/ or production-named scripts.
Result: every branch in this snapshot is UNMERGED. Branches with 0 changed files (beast-mode-v3,
codex/kxbtc15m-live-strategy, codex/order-reconciliation-safety) have no divergent content. Branches with production-path
changes (most of them, 41 to 163 files each) are deferred under the production-protection rules. Branches with few
production paths (claude/accuracy-research, claude/final-candle-integration, codex/ai-intelligence-independent-audit,
codex/claude-combined-preview, codex/urgent-preview-ai-repair, codex/opening-gap-repair, codex/kxbtc15m-signals-display)
are candidates for a later content review.
NOT DONE: content review of each branch (what its research claims, whether its tests pass, whether its findings are
evidence). That is R90-131F and stays open. No branch is integrated.

## Content review log (R90-131F, in progress)
### codex/kxbtc15m-signals-display (reviewed 2026-12-12, isolated detached worktree, no merge)
- Changes: 25 files, +1327/-38; touches src/signals_display (production-facing display code) and adds an Oracle restore rehearsal test.
- FINDING (defect): src/signals_display/runtime.py line 10 imports the POSIX-only `resource` module unconditionally, and
  scripts/benchmark_signals.py does the same. On Windows the signals display cannot be imported; 3 test files error during collection
  (test_signals_market_history, test_signals_responsiveness, and one more) and the test run is interrupted. Not fixed here (branch not merged).
- Claims: docs/SIGNALS_DISPLAY.md states "edge unverified" and "no present claim of 90% accuracy or profitable edge". No
  numeric accuracy claim found in this branch's docs.
- Tests that could run on Windows: test_oracle_restore_rehearsal, test_signals_ai_status, test_signals_browser,
  test_signals_streaming, test_signals_scalp_paper: not fully run because collection of the group was interrupted by the import error.
  Status: NOT VERIFIED on Windows.
- Verdict for this pass: NOT INTEGRATION-READY (portability defect; production-facing paths). Other candidates still unreviewed.

### claude/final-candle-integration (reviewed 2026-12-12, isolated detached worktree, no merge)
- Changes: 84 files, +15655/-521. Includes src/signals_display/runtime.py with the same unconditional POSIX-only `resource` import as above.
- FINDING (defect): tests/test_signals_ensemble.py fails collection on Windows with ModuleNotFoundError 'fcntl' (POSIX-only);
  4 collection errors interrupted the test run. Not fixed here (branch not merged).
- Claims: docs/SIGNALS_DISPLAY.md says "edge unverified" and "no present claim of 90% accuracy or profitable edge".
  docs/OPERATION_KALSHI_BEAST_STATUS.md labels its "Selective 80% accuracy objective" IMPLEMENTED / UNVERIFIED (an objective, not a result).
- Verdict for this pass: NOT INTEGRATION-READY on Windows (POSIX-only imports in production-facing code). Test results not established.

### codex/ai-intelligence-independent-audit (reviewed 2026-12-12, isolated detached worktree, no merge)
- Changes: 82 files, +14576/-395; includes a leakage-safe opening research commit (e02033e).
- FINDING (defect, Windows): POSIX-only imports in production-facing code: src/signals_display/runtime.py (resource),
  src/signals_display/model_registry.py (fcntl, used for file locking), scripts/start_dashboard.py (POSIX module).
  Test collection on Windows: 21 errors from 'resource', 3 from 'fcntl'; the test run is interrupted. Not fixed here.
- Claims: docs/SIGNALS_DISPLAY.md says "edge unverified" and "no present claim of 90% accuracy or profitable edge";
  docs/OPERATION_KALSHI_BEAST_STATUS.md labels a "Selective 80% accuracy objective" IMPLEMENTED / UNVERIFIED (an objective, not a result).
- Verdict: NOT INTEGRATION-READY on Windows (POSIX-only imports in production-facing code); test results not established.

### codex/opening-gap-repair (reviewed 2026-12-12, isolated detached worktree, no merge)
- Commit 7ba1763 "Correct historical trade candle recovery"; 64 files, +7880/-289.
- FINDING (defect, Windows): the same POSIX-only imports as the branches above (src/signals_display/runtime.py,
  model_registry.py, scripts/benchmark_signals.py, scripts/start_dashboard.py). Test collection on Windows: 1 skipped,
  23 errors (test run not established). Not fixed here.
- Claims: same docs as above; "edge unverified" / "no present claim of 90% accuracy or profitable edge";
  "Selective 80% accuracy objective" is IMPLEMENTED / UNVERIFIED (an objective, not a result).
- Verdict: NOT INTEGRATION-READY on Windows; test results not established.

### codex/opening-reset-repair (reviewed 2026-12-12, isolated worktree, no merge)
- Head 32fb699 "Add guarded preview 8768 switch"; 65 files, +8695/-305.
- FINDING (defect, Windows): same POSIX-only imports (runtime.py, model_registry.py, benchmark_signals.py, start_dashboard.py).
  Test collection on Windows: 1 skipped, 23 errors. Not fixed here. Verdict: NOT INTEGRATION-READY on Windows.

### codex/urgent-preview-ai-repair (reviewed 2026-12-12, isolated worktree, no merge)
- Head ea2551e "Keep live prediction workers resilient"; 63 files, +7565/-265.
- FINDING (defect, Windows): same POSIX-only imports. Test collection on Windows: 1 skipped, 23 errors. Not fixed here.
  Verdict: NOT INTEGRATION-READY on Windows.

## Automated screen of all remaining branches (R90-131F, screen only; NOT a content review)
Method: each remaining remote branch checked out to a temporary detached worktree; grep for POSIX-only imports (resource,
fcntl) in src/ and scripts/. Worktrees removed after each check. No merge.
Result: 62 of 62 remaining branches contain POSIX-only imports in 4 to 8 files (20 branches: 4 files; 23: 6; 17: 7; 1: 5; 1: 8).
Test collection on Windows was NOT captured by this screen (the collect column came back empty), so no collection count is claimed here.
Consequence: no branch in the inventory is integration-ready on Windows. Content review (research claims, test evidence)
is done for 5 branches only (kxbtc15m-signals-display, final-candle-integration, ai-intelligence-independent-audit,
opening-gap-repair, opening-reset-repair, urgent-preview-ai-repair: six, see above). The other 56 need content review.
