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
| Engine C data + trainer | `scripts/orderbook_service.py` (10-level snapshots, `orderbook_levels.sqlite3`), `scripts/research_engine_c.py` (DeepLOB-lite, TLOB-lite, causal TCN) | capture awaiting install; trainer verified on synthetic data |
| Engine D | `scripts/tsfm_adapters.py`, `scripts/research_engine_d2.py` | Chronos-Bolt tiny/small, Chronos-2, TimesFM 2.5, TiRex zero-shot; no incremental value so far |
| Engine K | `scripts/research_flip_k2.py` | Kalshi trailing mid is the reference; order flow added nothing yet |
| Feature-family ablation | `scripts/research_ablation.py` | MOM/CHART/PRESSURE/REVERSAL/CROSS add-one and leave-one-out |

## Copilot assignments (Claude will not start these)
1. Engine C: **LiT** and **LOBERT**-style models added to `research_engine_c.py` (same tensor interface
   `tensor_at()`, same `score()`); keep < 100k parameters, CPU-trainable; synthetic-data unit tests.
2. Master ensemble optimisation in `research_master.py`: calibrated stacking (Platt / isotonic on a time-ordered
   holdout), disagreement-aware abstention, ablation tables. Must beat the best single engine with a
   market-clustered CI on later data.
3. Engine E: contract-price target models (predict the executable bid at +120..300 s as a distribution; evaluate
   pinball loss and net after fees) using `research_xex.build()` samples.
4. Engine K alternatives: hazard / survival model for late flips on FLIP1-style rows (`research_flip_k2.py`
   interface), compared with Kalshi mid by Brier with market bootstrap.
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
- Draft PR: pending publication.

### Next

1. Publish this isolated correction as a draft PR against `fix/opening-selection-learning`.
2. Keep Engine C model training deferred until the order-book level history has accumulated enough data; use the current status queue as the source of truth.

### Integration record (Claude)
- 2026-12-02 ~19:05Z: `a5baf2b` reviewed (correct: stale-quote fields omitted, fail-closed freshness) and merged into `fix/opening-selection-learning`; installed together with the master recorder once CI passes.
