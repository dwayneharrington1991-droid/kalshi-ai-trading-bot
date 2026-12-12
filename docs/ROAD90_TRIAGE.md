# Triage of the 17 not-absorbed Codex/Copilot branches (90149 item 2)

Date: 2026-12-12. Reference: `origin/integrate/road90-codex-chain` at 82debd4 (before this document).
Method: each branch's unique commits and changed files were read with git (review at commit and file level for all 17).
Isolated tests were run only on the three branches that change research scripts or tests and no production code.
Nothing was merged. The cherry-pick of one candidate was aborted, so the integration branch is unchanged.

## Research-only candidates: isolated tests run
| Branch | Unique commits | Isolated tests | Decision |
|---|---|---|---|
| codex/first6-price-research | 2 | 5 failed, 10 passed (`test_export_verified_order_flow.py`) | NOT integrated: its own tests fail |
| codex/opening-sequence-research | 2 | 13 passed on the branch | NOT integrated: integrate already has an equivalent `research_opening_sequence.py` (later commit 7312523), which passes its 7 tests; the two differ by 6 lines. Overwriting would discard newer work. |
| codex/phase5-final-verification | 3 | 2 failed, 1 passed, 2 skipped | NOT integrated: its own tests fail |

## Production-touching branches: NOT tested here, NOT integrated (owner review needed)
These change live-service code (signal dashboard, paper trading, scalp notifications, smart-scalp service, 8768 monitor, desktop supervision). Under 90149 they cannot be merged without a separate production review.
- codex/accuracy-stability-assist (PR #5, merged; touches order-flow scripts)
- codex/phase3-independent-ai-research (signals display)
- codex/phase5-accuracy-validation (signals display, settled audit)
- codex/8768-journal-memo-parity (live 8768 monitor, multi-asset, opening models)
- codex/claude-combined-preview (dashboard HTML, monitor)
- codex/kxbtc15m-signals-display (dashboard, monitor, start_dashboard; PR #2 open)
- copilot/pr21-independent-verification (paper_trading engine; touches real ledger code)
- copilot/sledgehammer1-parallel-intelligence (scalp_master, scalp_notify, scalp_targets)
- copilot/sledgehammer-integration-20261205 (smart_scalp_service, scalp_notify)
- codex/scalp-2to5m-research-20261130 (scalp status API; PR #6 draft)

## Branches with open PRs owned by their authors (deferred to those PRs)
- codex/sledgehammer-six-day-readiness (PR #18 draft)
- codex/r3-desktop-resource-recovery (PR #20 draft)
- codex/r3-export-feed-isolation (PR #19 draft)

## Remaining
- codex/opening-evidence-validation: scripts include capture and live-window scripts; not triaged in depth; touches production-adjacent capture code. Owner review.
