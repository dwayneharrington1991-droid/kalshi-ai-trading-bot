# SLEDGEHAMMER 1 — handoff for GitHub Copilot (parallel development)

Lead integration / production deployment: Claude Code on `fix/opening-selection-learning` (draft PR #4).
Copilot works on `copilot/sledgehammer1-parallel-intelligence`, branched from `fix/opening-selection-learning`,
and opens DRAFT pull requests into `fix/opening-selection-learning`. Claude reviews, tests and integrates; only
Claude installs on the Oracle server. Persistent engine status and task queue: `docs/SLEDGEHAMMER1_STATUS.md`.

## Hard rules (non-negotiable)
- MANUAL TRADING ONLY. No code that places, cancels or modifies orders; no order endpoints; read-only API use.
- No credentials, account identifiers, private keys or real trade data in commits.
- Never change production models, thresholds, ports (8765, 8767, 8768, 8770), dashboards, Telegram behaviour or
  account/risk safeguards. New predictive work is research or SHADOW only until prospectively validated.
- Frozen prospective experiments must not be contaminated: XEX-TOX (`research_artifacts/hznp/xex_frozen_toxicity.json`),
  XEX-CHART2 (`xex_frozen_chart2.json`), FLIP1. Do not refit, re-threshold or look at their prospective windows
  (markets opening >= 2026-12-02T03:30Z for TOX, >= 16:30Z for CHART2) for model selection.
- Model selection on data up to 2026-12-02T03:30Z only; anything later is reserved for prospective tests.
- Report accuracy honestly: chronological splits, market-clustered CIs, net after both Kalshi fees with 5 s and 10 s
  human delay. No fabricated confidence; "not validated" is the default label.
- Research code must not be imported by services (`scripts/smart_scalp_service.py` and its imports).
- Tests: `pytest -q`; new code needs tests that run on Linux CI without network or GPU.

## What exists (use, do not duplicate)
| Area | Files | State |
|---|---|---|
| Research framework (labels, economics, groups, fit, cluster CI) | `scripts/research_xex.py` | 30 s grid; labels = executable bid direction at 120/180/240/300 s; `econ[L][h]` net after fees |
| Feature families | `GROUPS` in `research_xex.py` | BASE, COINBASE, KRAKEN, FLOW, ALTS, CANDLES, LAG, KMICRO, TOXICITY, CHART2, DEPTH2, REGIME, ANTICIP |
| Frozen evaluator | `scripts/research_xex_frozen.py` | one look per test when 100 markets complete |
| Live shadow scanners | `scripts/scalp_opportunity.py`, `scripts/scalp_chart2.py` | installed on 8770 (`dd62219`) |
| Master decision shadow recorder | `scripts/scalp_master.py`; ablation `scripts/research_master.py` | implemented, awaiting CI/install |
| Engine C data + trainer | `scripts/orderbook_service.py` (10-level snapshots, `orderbook_levels.sqlite3`), `scripts/research_engine_c.py` (DeepLOB-lite, TLOB-lite, causal TCN, LiT-lite, LOBERT-lite) | capture installed 2026-12-02 19:08Z; gather roughly 3 days before training/evaluation |
| Engine D | `scripts/tsfm_adapters.py`, `scripts/research_engine_d2.py` | Chronos-Bolt tiny/small, Chronos-2, TimesFM 2.5, TiRex zero-shot; no incremental value so far |
| Engine K | `scripts/research_flip_k2.py` | Chronological K2 train/calibration/validation scaffolding; no real K2 results from this workspace |
| Feature-family ablation | `scripts/research_ablation.py` | MOM/CHART/PRESSURE/REVERSAL/CROSS add-one and leave-one-out |

## Copilot assignments (Claude will not start these)
1. Engine C: **LiT** and **LOBERT**-style models added to `research_engine_c.py` (same tensor interface
   `tensor_at()`, same `score()`); keep < 100k parameters, CPU-trainable; synthetic-data unit tests.
2. Master ensemble evaluation tooling is implemented; run calibrated stacking, disagreement-aware abstention,
   and ablations only after the recorder has enough non-prospective data. No performance gain is established.
3. Engine E contract-price evaluation tooling is implemented for executable-bid distributions, target hits, and
   delayed entry/exit economics. Run only on pre-registered pre-prospective data; no real results are available.
4. Engine K chronological calibration safeguards are implemented. A distinct hazard/survival architecture remains
   pending development-only labels and a check against Claude's current FLIP1/strike-crossing work.
5. Engine D complements: PatchTST-style small model trained (not zero-shot) on Kalshi contract-mid paths, Dec 1
   train / Dec 2 00:00-03:30Z validation only.
6. Independent review and regression tests of `scalp_master.py`, `scalp_opportunity.py`, `research_xex_frozen.py`.

## Claude (lead) is doing
- CI, installs and production verification (Engine C capture, master recorder), memory/health monitoring.
- Engine D evaluation (all five zero-shot TSFMs), feature-family ablation, frozen-test evaluations, FLIP1 daily,
  Engine F derivatives features, Engine G scanner calibration, Engine I additional venues, status upkeep.

## Data (no raw data in git)
Local research copies are exported from the Oracle server by Claude (Kalshi 15-minute capture JSONL.gz, Coinbase /
Kraken per-second book CSV, cross-asset CSV). Copilot should write code against the loader interfaces and test with
synthetic data; Claude runs it on real data and reports results back in the PR.

## Copilot log (maintained by Copilot; integrated by Claude)

Updated 2026-12-02.

### Completed

- Fixed master shadow rows to distinguish fresh Kalshi quotes from stale or missing quotes. Stale rows keep their timestamp and independent exchange-flow fields, but omit Kalshi bid/ask/mid and Kalshi momentum inputs so they cannot be mistaken for executable observations or scored as market features.
- Updated the Smart Scalp market loop to pass its quote-freshness decision into the recorder and fail closed if freshness could not be calculated during that loop.
- Added a regression test for stale quote handling.

Files: `scripts/scalp_master.py`, `scripts/smart_scalp_service.py`, `tests/test_scalp_master.py`.

Validation: `66 passed` across `tests/test_scalp_master.py`, `tests/test_smart_scalp_service.py`, and `tests/test_scalp_opportunity.py`; `git diff --check` passed.

No accuracy, profitability, or live-trading performance is claimed. No alert, order, credential, production, or frozen experiment behavior was changed.

### Integration

- Branch: `copilot/sledgehammer1-parallel-intelligence`, based on Claude's latest `fix/opening-selection-learning` head.
- Fix commit: `a5baf2bcdc36301e218e379477aeb9f19d9bb754` (`Exclude stale Kalshi quotes from shadow records`).
- The change is shadow-recorder-only and adds no dependencies. It is not deployed or ready for production installation; review and CI are still required.
- Intended PR base: `fix/opening-selection-learning`, to keep Claude's existing work out of the Copilot change.
- Initial correction was reviewed and merged by Claude into `fix/opening-selection-learning` at `8785730`.

### Next — prioritized queue

1. Keep Engine C models research-only; wait for sufficient captured 10-level history and CPU PyTorch before training/comparing against DEPTH2/TOX baselines.
2. Run the contract-price and K2 evaluators only on demonstrably development-only data; do not inspect or use protected XEX/FLIP prospective outcomes.
3. Run master calibration/ablation only after useful shadow coverage exists; select gates on calibration data and report paired market-clustered intervals on untouched later data.
4. Develop a PatchTST complement or distinct hazard model only after checking Claude's newest work for overlap; use synthetic tests until safe development data exists.
5. Obtain independent provenance for the XEX-CHART2 evaluator clarification before treating its no-look claim as verified.

### Integration record (Claude)
- 2026-12-02 ~19:05Z: `a5baf2b` reviewed (correct: stale-quote fields omitted, fail-closed freshness) and merged into `fix/opening-selection-learning`; installed together with the master recorder once CI passes.

- 2026-12-02 19:37Z: master recorder incl. `a5baf2b` INSTALLED on 8770 (`cfbf1e5`, CI green); verified 4 engines per row.
- 2026-12-02 ~19:40Z: `b7aca66` (LiT-lite, LOBERT-lite, calibrated selective master, frozen digests) reviewed and merged (`e27cf94`).
  The 2 PyTorch-skipped tests pass in Claude's research venv (torch 2.15 CPU). Provenance concern accepted: disclosure added
  to both freeze files; the frozen decision now requires BOTH the strict original reading and the clarified reading.

### Parallel research update (Copilot)

Branch fast-forwarded to Claude's reviewed coordination head `8785730795f441d2b62f596894b9d23fb6b81b4a` before these changes, then merged Claude's collector-status update `cfbf1e58524c49eaf88f9fbd03ef31e4d43c13d9`. New work remains research-only.

- Engine C: added `lit_lite` (structured 10-second x 2-level patches, spatial self-attention, temporal LSTM) and `lobert_lite` (small causal Transformer over one snapshot token per second). Both use the existing `(batch, window, 10 levels, 5 channels)` input and scalar-logit interface; parameters are analytically below 100k and no dependencies or weights were added. The names indicate adaptations, not reproductions. LiT paper: https://doi.org/10.3389/frai.2025.1616485 (CC BY 4.0); LOBERT paper: https://arxiv.org/abs/2511.12563 (v2, CC BY 4.0). LOBERT's paper is a pretrained message-level encoder; no matching official implementation was located, and these snapshot inputs cannot reproduce its message tokenization or pretraining. No external code or weights are used.
- Master AI: added time-ordered train/calibration/test slices with a horizon-plus-five-second purge, Platt calibration, calibration-only disagreement/confidence gates, leave-one-engine-out ablation rows, and paired market-clustered CIs against the strongest calibration-slice single engine on identical selected test calls. This is evaluation tooling only; no real shadow data was available here, so no ensemble result is claimed.
- Frozen evaluator review: the evaluator now verifies normalized SHA-256 digests for both registered candidate model files and rejects changed candidates. This closes a reproducibility gap; the integrity check does not establish that historical prospective outcomes were never viewed.
- Timing caveat: XEX-CHART2's frozen window begins at 2026-12-02 16:30Z, while the evaluator/clarification commit is timestamped about 18:48Z. The clarification artifact states it preceded any prospective look, but repository history alone cannot verify whether anyone had access to interim observations. Copilot did not read prospective evaluation outputs; request independent provenance before calling the no-look claim verified.
- Exact changed files: `scripts/research_engine_c.py`, `scripts/research_master.py`, `scripts/research_xex_frozen.py`, `tests/test_research_engine_c.py`, `tests/test_research_xex_frozen.py`, and `tests/test_scalp_master.py`.
- Tests: `72 passed, 2 skipped` across Engine C, frozen evaluator, master, Smart Scalp service, and opportunity scanner tests. The two skips are model forward/causality checks because PyTorch is not installed in this workspace; those tests run when PyTorch is available. Syntax compilation and `git diff --check` passed.
- Performance results: none. No order-book history or master shadow JSONL was present for genuine training/evaluation. Do not interpret synthetic unit tests as trading evidence.
- Runtime notes: existing Engine C training already requires optional PyTorch. New architectures add no package dependency. Analytic sizes are approximately 20.4k LiT-lite and 18.9k LOBERT-lite parameters; forward/training time and peak CPU memory remain unmeasured.
- Commits: `686a3939116a0f93b4d23dd7f809f0940876f52e` (Engine C models), `184e9c6347a7577c350566bc67b6ccc0cd4e6282` (master ensemble research), `b5cb4f9d82e60aaf7b5309b19dbfa0d2aa1c3735` (frozen candidate hashes), and `015ce0b938a7bee83ec211f6d89ca004b8561520` (handoff update).
- Branch pushed through `e4ea382217baec159f90c453fad1781e00bd2315`. No Actions run appeared for the branch and the available GitHub tools could not create a draft PR. Draft-PR comparison link (base `fix/opening-selection-learning`): https://github.com/dwayneharrington1991-droid/kalshi-ai-trading-bot/compare/fix/opening-selection-learning...copilot/sledgehammer1-parallel-intelligence?expand=1. Do not install or promote any component.

### Contract-price research (commit `f2ca49e`; validation tooling only)

- Added `scripts/research_contract_price.py` to predict and replay both UP/DOWN contracts on a 30-second grid, with 30/60/90/120/180/240/300-second horizons and 5/10-second manual entry and exit delays. It reuses causal XEX feature groups and the protected-aware market loader; the script is not imported by runtime services.
- Entry requires a fresh, size-qualified ask no worse than the decision ask. Exit replay uses executable bids and fees; absent quotes fall back to later bids, then known settlement, then a conservative loss if unresolved. Missed entries count as zero-net opportunities, not successful fills. The report separates directional accuracy, target-hit probabilities, profit probability, forecast error, coverage, and market-clustered net expectancy.
- Added +1/+3/+5-cent net-target exits with reaction delay, compared against fixed max-hold exits at each horizon (including 300 seconds). Drawdown is explicitly labeled non-portfolio because the sampled opportunities overlap and do not define a realizable position-sizing policy.
- Data use is bounded to markets opening before 2026-12-02 03:30Z; train/calibration/validation partitions are chronological by market open with a full 15-minute market purge at split boundaries. No real market data was available or evaluated in this workspace; synthetic tests establish code behavior only. Do not infer predictive value or profitability.
- Validation: 42 passed across contract-price, execution primitives, frozen evaluator, and shadow-horizon/master regression tests; `py_compile` and `git diff --check` passed.
- Files: `scripts/research_contract_price.py`, `tests/test_research_contract_price.py`. Commit `f2ca49e0ff53d40e34a815a467acfadca81584ca` is published on `copilot/sledgehammer1-parallel-intelligence`; no production installation or promotion.

### Engine K calibration safeguards (commit `44fc153`)

- Updated `scripts/research_flip_k2.py` to use disjoint chronological train/calibration/validation market groups (60/20/20), fit Platt calibration only on its dedicated slice, and report raw versus calibrated validation Brier scores, reliability bins, and market-bootstrap differences against Kalshi's mid.
- If the calibration slice has fewer than 20 rows or lacks both outcomes, the report marks K2 `UNCALIBRATED` and withholds calibrated metrics instead of presenting raw scores as calibrated probabilities. Malformed leaders, labels, probabilities, and checkpoints now fail explicitly.
- Synthetic-only validation: 19 passed across K2, the separate strike-crossing/settlement evaluator, and contract-price tests. No FLIP1 rows or prospective outcomes were loaded or used; there are no K2 performance results.
- Files: `scripts/research_flip_k2.py`, `tests/test_research_flip_k2.py`. Commit `44fc153` is published on `copilot/sledgehammer1-parallel-intelligence`; no prospective or real K2 results are claimed.

### Recovery audit (2026-12-02)

- Recovered branch state: `copilot/sledgehammer1-parallel-intelligence` at merge head `cd02a19`; origin is still at `6307c50`, with six local commits ahead before the merge line. The worktree preserved existing modifications and `.oracle-pipeline-work/` remains untracked.
- Existing uncommitted work includes Telegram three-line TESTING BUY/SELL routing, restart restoration, stale/previous-market rejection, conservative missing-horizon scoring, dashboard unscored visibility, FINAL5 immutability, and related tests.
- Bug discovered: the 8769 archive guard could correctly block an open journal but report only “a process still names the journal,” while the safety contract/test expected the operational phrase “the journal is still open.”
- Bug fixed: `deploy/oracle/archive_8769_journal.sh` now reports process-command-line references as “the journal is still open.” Removal behavior and file scope are unchanged.
- Validation: `tests/test_archive_8769_journal.py` passed 4/4 after the fix. The preserved notification/scalp slice passed 203/203. A repository-wide run was attempted; it reached 2464 passed, 18 skipped, 60 failed, and 86 setup errors, dominated by environment-sensitive deployment/listener, service-fixture, and async-fixture failures. It is not a usable CI-green result.
- GitHub CI: `gh` is unavailable in this workspace, and no Actions run or PR status could be queried locally. No new commit was created and no push occurred during recovery; preserve uncommitted work until Claude reviews and integrates it.
- Claude integration priority: review the existing notification/routing and immutable-journal corrections, rerun Linux CI in the normal environment, then integrate/push only after the 203-test slice and archive test are green.
- Remaining: separate environment-dependent deployment failures, async fixture compatibility, genuine Telegram delivery latency verification, prospective prediction accuracy, real sell-target validation, stale-data evidence, and the protected frozen/FLIP prospective queues. These remain no-install/no-promote work.

### CPU and scoring follow-up

- Confirmed CPU hotspot: `Minute6Runner.write_latest()` recomputed the seven-day scoreboard on each five-second loop, scanning historical outcome and prediction tables. Added a 60-second in-memory cache; the displayed elapsed/complete window fields still advance on cache hits, and failures are not cached. A local synthetic benchmark with 20,000 historical rows per table across five tables measured 2.426 CPU-seconds for 10 uncached calls versus 0.251 CPU-seconds for cached loop calls (89.6% less for this workload only). This is not an Oracle-wide CPU benchmark.
- Corrected Master shadow vote eligibility: LIVE exchange-flow values now require at least 30 seconds of finite, in-range coverage in the 60-second window. Non-finite, boolean, or out-of-range model probabilities are omitted rather than counted as votes.
- Confirmed and fixed a restart cooldown defect in both inherited shadow scanners: `new_market()` cleared the per-side cooldown even when the ledger already contained a signal for that same ticker. A regression test reproduced the duplicate within 20 seconds after restart; cooldown is now restored from the latest per-side ledger timestamps, with new opportunities allowed after 60 seconds.
- Preserved conservative shadow scoring: a missing executable horizon bid is counted as a full-loss estimate after fees, including legacy unscored exits in summary totals; the append-only ledger is not rewritten. This is a conservative measurement rule, not a realized-fill claim.
- Fixed a credential-file permission defect found in the repository run: the key bootstrap's `umask 077` still produced published mode `0646` in the test environment. The staged PEM and both env files now receive explicit `chmod 600` before verification/publication. The prior regression failed at `0646`; all 3 key-installer tests now pass.
- Focused validation after these changes: 177 passed, 1 skipped across scheduler, Master, shadow opportunity, service, notification, archive guard, and key-installer tests. `git diff --check` passed.
- Repository-wide run before the explicit chmod fix: 2,555 passed, 18 skipped, 59 failed, 11 warnings in 1,006 s; no setup errors. The permission failure is fixed by the focused rerun. Other failures are concentrated in Oracle deployment/retirement and live-verification tests; traces include blocked preflight, missing 8768/28768 listeners, and “old process never stopped.” The `test_specialist_opening` failure explicitly reports no listener on 8768; `test_verify_8768_live` reports `LIVE_8768: NOT RUNNING`. Deployment-test preflight reported this runner had 2 CPUs and no free swap; these are not Oracle measurements. The earlier recovery run recorded 2,464 passed, 18 skipped, 60 failed, and 86 setup errors. Counts alone do not prove each remaining failure is environment-only; compare individual failures in the supported Linux CI/deployment test environment before dismissing them.
- No production process profile, Oracle CPU/swap measurement, missed-opening root cause, genuine prospective accuracy, or net profitability result is available from this workspace. Do not infer any of these from synthetic tests.

#### Claude integration and evidence request

1. Review the scheduler, Master eligibility, shadow cooldown/scoring, and credential-file permission changes and their tests on this branch; run Linux CI before integrating.
2. To measure Oracle resource use, run the existing read-only `deploy/oracle/collect_process_profile.sh 60` on Oracle when safe. It samples Python process/thread CPU, RSS, host load/swap/I/O wait, SQLite journal sizes, and 8768 preview timing only; it does not start, stop, signal, attach to, or modify services. Share sanitized measurements (no raw account data or credentials) so the CPU cause and missed-opening timing can be distinguished from local hypotheses.
3. Provide the affected opening timestamps and relevant scheduler/service logs to identify why the eight predictions were missed. The local code confirms the decision windows but cannot establish the production cause.
4. After review and CI, integrate the reviewed commit into `fix/opening-selection-learning`; only Claude installs or rolls back on Oracle. Keep all changes manual/shadow-only and do not promote models or enable orders.
- Commit/push: `8e8c1f1a482888913eb2f3218dcfdf63ad53e50f` (`Fix scoring and notification reliability`) is pushed to `copilot/sledgehammer1-parallel-intelligence`; it is not deployed or merged.

### Continued audit — 2026-12-05

- Reviewed Claude's current integration head `dd3b12c8f8e694572197e873a06e9bc11991a0a4` and verified two concrete incident causes from its commit evidence:
  - `84c0bf7bdb002873aa9f4f2318cc512cc7202e14`: the opening-window capture held a lazy read cursor on rollback-journal `sent.sqlite3` while querying slow flow data; the resulting shared lock blocked 8768 writes (`database is locked`). The fix materializes the openings and closes that DB before the trade scan. Verified Claude's complete capture test file from an isolated snapshot: 5 passed.
  - `4f99b254cec580cf9ab3e6e24f735a3dfd78c14b` and `dd3b12c8f8e694572197e873a06e9bc11991a0a4`: the capture scanned all Coinbase trades through the `(venue, trade_id)` primary key and repeatedly decompressed old daily files, overlapping its 15-minute schedule; the fix uses the receipt-time range index, limits prior-file reads to the two possible lookback days, and parses the small market-id prefix instead of decoding each ~17k-tick payload. The current patch also includes a regression checking the selected SQLite query plan.
  - `089f5a74f7a11356ffca691f0385ad424c02b7f4`: Claude reports the 8768 `/api/market-history` page taking about 56 seconds against a 10-second client timeout, with settlement capture stalled since Dec 2 21:16Z; minute-6, scoreboard and FINAL5 scoring therefore stopped updating. The new public-market-list settlement path with the server page as fallback is on Claude's branch. This explains scoring staleness, not the eight missed opening decisions.
- Latest checked PR #4 hosted results: the no-credentials test job and gitleaks scan succeeded on the current head; the separate deploy-workflow test job was still in progress at the last query. Its production job is gated to `workflow_dispatch` on `main`, not a pull-request run. No deployment was initiated by Copilot.
- Claude's subsequent commit `c429be84dbaf7c23c35700a2fb19d1ec0317a473` identifies the repeated 8770 feed-down chain: `performance()`/`tp_metrics()` re-parsed the append-only ledger every minute, reportedly taking 13–32 s, holding the GIL through swap faults and blocking the quote loop for 20–60 s; Claude reports 82 feed-down notices per 24 h. Incremental parsed-row caches were added. This is a strong production-root-cause match for repeated scalp feed-downs, subject to correlation with the supplied incident timestamps.
- Cache review request for Claude before integration: in `performance()` and `tp_metrics()`, `last_id` advances only while iterating rows matching the target kinds. If unrelated event IDs accumulate after the last matching event, the next minute's `WHERE id > last_id AND kind IN (...)` re-scans that unmatched suffix. Capture a table high-water mark under the ledger lock and advance the cache cursor to it even when no relevant rows match; add a regression with unrelated-only tail events. Also measure retained cache RSS/peak memory on representative row counts: the current `performance` cache stores every parsed event dict for the lifetime of the read-only ledger object, and Oracle swap pressure is already reported. Do not copy or alter Claude's file in parallel; coordinate this review before merging.
- Reviewed Codex PR #8 (`codex/sledgehammer-scalp-economics`, head `aa22a3437cea955d6201ba181738e0b98dc449aa`). Its exporter is bounded to the pre-protected interval, uses read-only WAL connections and indexed range queries with per-query time/row limits, allowlists public market features and shadow-paper fields, excludes labels/protected payloads/manual or account data, and emits a checksummed manifest. Synthetic exporter regressions pass 4/4 from an isolated snapshot. PR #8's test CI was still in progress and its secret scan succeeded at last check. Oracle export remains pending Claude's authorized low-load run and private transfer; no raw dataset or private account data was accessed here.
- Cooldown compatibility review: the restart-persistent 60-second cooldown belongs only to the frozen TOX/CHART research scanners. Claude's separate `TargetScalper` remains one open target scalp per market and permits independent re-entry after closure; its exit-second guard is not changed by this patch.
- Removed an avoidable read introduced by the earlier restart repair: after startup restoration, market rollover now copies per-ticker/per-side last-signal times from the already-loaded ledger rows instead of issuing a new full-ledger query. The regression asserts no SQL executes on `new_market()` after restore. Updated focused slice: 177 passed, 1 skipped.
- Post-credential-fix repository-wide rerun completed: 2,556 passed, 18 skipped, 58 failed, 11 warnings in 977.90 s. This is one fewer failure and one more pass than the preceding run (2,555 passed, 59 failed), consistent with the focused key-installer fix. The failures are not all established as environmental: deployment-job failures include explicit safe-preflight blocks because this runner had 1,943 MiB free disk against a 10,240 MiB minimum; other failures include “old process never stopped,” missing listener/verification state, and retirement checks, which still need supported Linux CI or an isolated root-cause review. Do not weaken the deployment gates or treat this count as a clean test result.
- At the latest check, PR #4's test jobs and PR #8's test job remained in progress; the completed gitleaks scans succeeded. Branch remains clean except for the pre-existing untracked `.oracle-pipeline-work/`, which was preserved. The review snapshots in `/tmp` were cleaned after the full run.
### Integration continuation — 2026-12-05

- Prepared an isolated integration branch, `copilot/sledgehammer-integration-20261205`, directly on Claude's `fix/opening-selection-learning` head `cfdde917ce57ec3961a4353d7ff3974096512c90`. It carries the verified Copilot changes from `11425df7359e8f84f6eb23e88df856960d06b6df`, resolving overlaps in favor of Claude's current target-scalper wiring and notification behavior. This is an integration candidate only; it has not been installed or validated on Oracle.
- Integration commit: `fc57e6f` (`Integrate verified Sledgehammer reliability fixes`).
- Fixed the incremental metric-cache cursor so `performance()` and `tp_metrics()` capture a ledger high-water ID and advance past unrelated event kinds. This prevents repeatedly scanning an unmatched event suffix. A regression appends irrelevant rows before new metric events and verifies both correct results and cursor progress.
- Confirmed a release-readiness gap: the first full historical performance report is intentionally delayed 240 seconds, longer than the 90-second 8770 installer soak. The installer now waits up to six minutes for a complete, fresh `performance` report before the existing soak and continues checking report freshness during the soak; it rolls back if the report is absent or stale. The wait uses a wall-clock deadline, including slow status requests. The service publishes `performance_updated_at` only after the report is computed. This closes the early-soak false-positive but needs Claude's review and an on-host dry run before production use.
- Focused integration validation: **162 passed, 1 skipped** across scheduler, MASTER eligibility, opportunity, service, visibility, notification, archive, credential-installer, and upgrade-installer tests. Shell syntax, Python bytecode compilation, and staged/unstaged `git diff --check` passed. No full local suite rerun was done because the workspace's prior full run showed restrictive free-disk preflight; use hosted Linux CI for the integration branch.
- The prior hosted Linux CI run on Claude PR #4 (`cfdde91`) reported **2,651 passed, 19 skipped, 11 warnings**. This does not validate the integration candidate. The latest Codex PR #8 head is `8345dbd11704f598fb171c4073d65f05fd0601ee`; its gitleaks scan passed and its hosted test job was still in progress at the latest check. Codex's read-only bounded exporter enforces the pre-protected cutoff, indexed/range-limited SQLite reads, allowlisted public/shadow fields, and a checksummed manifest; synthetic exporter tests cover cutoff, account-field omission, protected rows, and refusal of non-indexed access. No authorized Oracle export or genuine development bundle is present here, so no real-data model or profitability result is available.
- Small exporter optimization for Codex to consider before running on Oracle: `paper_events()` currently does an additional indexed `events` lookup for each eligible row to extract allowlisted JSON fields. Folding those four `json_extract()` fields into the page query would remove the N+1 query pattern while preserving the field allowlist and ID-range scan. This was not changed on Codex's branch.
- Oracle CPU/swap, cache RSS growth, complete AI-engine readiness, the eight missed opening calls, and live feed interruption timing remain unverified from this workspace. The cache retains parsed history for the lifetime of the read-only ledger object; no representative memory benchmark is available. Claude should correlate Oracle measurements/logs, verify the first full report and subsequent freshness through the installer soak, and provide an authorized eligible export before any further accuracy or expectancy conclusions.

### Follow-up on Claude's latest merged research branch

- Codex PR #8 was merged at `b42b5d571cf96ffc0ab5bdb85ab900712121e286` into Claude's branch. This makes its bounded public-data export and offline research candidates available there; it does not represent a trained or profitable model. Hosted tests for that latest merge were still running at the latest check.
- Claude's current PR #4 head is `df47b081cc62a1ed94a4ec7b7ae908d434167115` (the prior 8770 CI run on `cfdde91` passed 2,651 tests, 19 skipped; the current `df47b08` CI test job was in progress and its gitleaks scan passed). That head did not contain the report-readiness gate or the high-water cursor advancement. The isolated integration branch has now merged `df47b08` and preserves those two fixes alongside the full Codex research additions; this merged candidate has not yet run hosted CI.
- Added report-result memoization in `performance()`. If there are no new performance, data-defect, or target-prediction events and no append-only final5 forecast/outcome/conflict change, the exact previous report is reused rather than rebuilding every historical summary. The generation signature is the final5 row count, scored-outcome count, and conflict count. Prediction and prediction-outcome event kinds explicitly invalidate the report without being misclassified as trade records.
- Synthetic measurement on a local 20,000-event ledger: before, four repeated `performance()` calls averaged **0.13174 process-seconds per call** (range 0.11236–0.16624); after, the four calls averaged **0.0000688 process-seconds per call** (range 0.0000413–0.0001314), about **99.95% lower repeated-call CPU** for this unchanged-report workload. This does not measure first-report cost, calls after each new ledger event, Oracle resources, or memory usage. Focused integration tests now pass **164 passed, 1 skipped**, including report-cache invalidation for target predictions/outcomes and final5 outcome updates.
- The report cache does not bound the lifetime `rows`, `fills`, prediction, or outcome collections. Continued memory growth and the cost of rebuilding the entire report after each relevant event remain confirmed architectural risks without a representative production profile. Do not describe this change as a bounded-memory repair.
- Codex exporter review found a per-event JSON lookup inside `paper_events()`. Replaced that N+1 access with one indexed `id IN (...)` fetch per eligible page of up to 256 rows, only after the market/time/side allowlist filter. The query still extracts only the four permitted JSON fields; unrelated and protected rows are not decoded. Synthetic regression confirms two selected events require one detail query and preserve the same allowlisted output. Exporter tests pass 4/4.
- Combined merged integration selection passed **207 passed, 3 skipped**. One earlier combined run had one Telegram policy assertion fail; the same test passed in isolation and the full selected slice passed on repeat, so treat that as a non-reproduced intermittent result, not a confirmed fix or a clean full-suite result. The hosted no-credentials CI test job on Claude PR #4's `df47b08` was still running at the latest check; its gitleaks scan passed. Codex PR #8 is merged, but its latest hosted test job had also not completed at the latest check.
- Direct integration instructions: from Claude's current `fix/opening-selection-learning` checkout, run `git fetch origin copilot/sledgehammer-integration-20261205` and review `git diff HEAD..origin/copilot/sledgehammer-integration-20261205`; then merge that branch after tests pass. It contains `df47b08` as an ancestor plus the verified Copilot integration fixes and report-cache/export optimizations. Do not merge to `main`, run deployment, or use the integration branch as authorization to deploy.
- This environment has no PR-creation API/CLI available. Claude can review the pushed branch at https://github.com/dwayneharrington1991-droid/kalshi-ai-trading-bot/compare/fix/opening-selection-learning...copilot/sledgehammer-integration-20261205?expand=1 or merge it directly as above. The original workspace checkout remains untouched; all integration edits are on the isolated branch.
- Published integration commits: `fc57e6ff0b0562b823dd46121cae23f708d61386`, `738c29047b566aa3bb52339a2579673eb828b30b`, `37399bd9b43e5b8efcbd2b94005dfcd114d75cbb`, `71a079cfa2f5fb78dbc0370f9bb3ea2cf4afd7bc`, and `18e48f20f31e89c4f388ea0d558ed963b4ba201b`. Latest substantive code-change commit: `18e48f20f31e89c4f388ea0d558ed963b4ba201b`; handoff metadata was subsequently recorded in `3e148e5786eb6a7566fe14443d040cc0614944a0`.
- No production CPU/thread/RSS/swap profile was available. The capture CPU causes above are Claude's diagnosis from its production investigation/commit, not an independent before/after Oracle benchmark. The synthetic scoreboard benchmark remains the only quantified before/after CPU result from Copilot.
- Still unverified: the actual cause of the repeated scalp-feed-down alerts, the exact cause of the eight missed opening predictions (Dec 3 08:00–09:45 UTC), and whether their windows were AI WAITs or infrastructure misses. Ask Claude for sanitized service logs, opening timestamps, process profile and delivery/ledger rows; do not infer these from this code review. No live accuracy/profitability claim.
- Integration: commits `8e8c1f1a482888913eb2f3218dcfdf63ad53e50f`, `116ec9ad4a7d68c897f1a02cfb9c3c93a34ed1fb`, `2b4a29af24f7a8b96a01a7011106f33e4258011d`, and `93a5e0a228af701274ccb3038cf1b736dd8c7ee1` remain pushed to the Copilot branch, not merged or deployed. The GitHub PR-creation tool was unavailable during this turn; no Copilot PR was created. Draft comparison link for Claude's base `fix/opening-selection-learning`: https://github.com/dwayneharrington1991-droid/kalshi-ai-trading-bot/compare/fix/opening-selection-learning...copilot/sledgehammer1-parallel-intelligence?expand=1 . Request supported Linux CI/review before integration.

### Integration continuation — policy gate repair (2026-12-05)

- Resumed the isolated integration worktree at `9cc61764e3f2e6481d10abfdbb614f0bbda2a07b` and merged Claude's current `fix/opening-selection-learning` head `7e520031b734bfec105738c28eb7b43a33056159`. The merge is validated but not yet committed or pushed.
- Fixed the Ubuntu deploy-workflow test regression: a rejected legacy Telegram notice could remain `QUEUED` when throttling returned `DEFER`, because the authoritative policy check ran only after a `SEND` verdict. The sender now policy-checks SEND, DEFER, and rate-limited notices before retaining them; expired, stale, and disabled terminal statuses remain unchanged. The existing policy regression test reproduces and now passes.
- Preserved Claude's TargetScalper-only live route, report-readiness installation gate, cache high-water cursor, compact report memoization, and exporter query optimization. No TESTING delivery route or 60-second target-scalper cooldown was restored.
- Integration-focused local validation: **141 passed, 1 skipped** across cache/service, target scalper, notification policy, installer, visibility, model artifact, and exporter tests. Installer shell syntax and `git diff HEAD --check` pass. The hosted deploy-workflow job on Claude head `7e52003` had one failed test (`test_policy_gate_blocks_legacy_kinds_even_when_the_config_allows_them`, 2,692 passed, 19 skipped); rerun hosted CI after publishing this fix.
- The full historical cache remains unbounded: raw row batches are streamed and unchanged reports are memoized, but compact lifetime prediction/outcome collections and full recomputation after relevant events still need measured bounding. No representative production memory benchmark was available. The private 107-market dataset and production logs are unavailable here; no new accuracy or profitability claim is made.
- Published merge commit `1ad94838c2d6a3c42f57d84bd000fa2bf8e12fa9` to `copilot/sledgehammer-integration-20261205`; it has parents `9cc61764e3f2e6481d10abfdbb614f0bbda2a07b` (integration tip) and `7e520031b734bfec105738c28eb7b43a33056159` (Claude's branch tip). GitHub Actions did not start for the branch push because CI runs on `main` pushes and pull requests only. The integration-focused local suite passed; a PR is needed to obtain hosted full-suite validation. No PR or deployment was initiated. Claude remains the only production deployment lead; manual trading only, no automatic orders.
