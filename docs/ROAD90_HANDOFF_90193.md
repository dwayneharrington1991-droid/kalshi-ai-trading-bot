# ROAD TO 90 handoff (command 90193, written before any context compaction)

Branch: integrate/road90-codex-chain (pushed). Preserve commands 90128–90193. Safety: manual trading only; no orders;
no production change; no protected-data contamination; no fabricated accuracy; no unvalidated alerts; no paid spend.

## Scheduled Windows tasks (all development only)
- Road90EligibilityMonitor (existing, untouched) — 10 min, 5-min limit.
- Road90TrainingJob — 10 min, 5-min limit: eligibility pass, writes ~/.kalshi-research/training_eligible.json marker.
  Verified exit 0; heartbeat ~/.kalshi-research/training_heartbeat.jsonl; awaiting_data (0 eligible files).
- Road90TrainingRun — 30 min, 2-hour limit: fits only from marker and labelled rows; registration files; no overwrite.
  Verified exit 0, awaiting_data.
- Road90ShadowScan — 30 min, 60-min limit, forecast venv pythonw: persistent shadow pass (scheduled scanner, research).
  First pass started 12:16 local; verify ~/.kalshi-research/shadow_heartbeat.jsonl. NOT yet verified at time of writing.

## Commits this stretch (key)
- 6336b19 fix: duplicate fee_cents removed in 6f6c7e1 (ledger range check kept).
- 4cb2703 combined shadow pipeline; 187/188/189 runs: 188 crashed (Chronos-Bolt 3-D context) and 189 crashed (unknown model) — logs kept.
- 969d913 / 7b27255 / 1f909c9 / ecbe98b / c00ca4d: Chronos-Bolt, TimesFM mean-column, Chronos-2 result, model residency, engine-failure isolation.
- 58cd51a MASTER fit + orchestrator; baebd1d/a409ffc/e2e2d3f/cd4bc81: training job, cache, marker hand-off, run.
- 38cc791 labelled loader; 05b99d2 side-aware labels, holdout, lifecycle (synthetic); f8e35c9 queue R90-189 progress.
- 7e163b5 persistent shadow pass; protected-window full-window rule (this commit, see git log).
- Run 190 VERIFIED: 27 records, zero engine errors, zero orders, all nine components incl. Chronos-2/Bolt.

## Active assignments (open)
- R90-183 combined shadow pipeline: SELL = band monitor only; FLIP = awaiting_data; Telegram not connected.
- R90-189 scheduled training: lifecycle verified only on SYNTHETIC fixtures; targets beyond ask-rise 15 s not labelled.
- R90-190 labelled loader: side-aware; ONLY 15 s ask-rise target paired; engine C (180 s) never paired.
- R90-191 expand targets/horizons; after-fee profit NOT measured; calibration only as holdout bins.
- R90-192 persistent shadow scan: built; first scheduled pass pending verification.
- R90-193 LOW-LATENCY WORKER: NOT STARTED. Requirements: resident models, per-second fast features, async slow models,
  stale rejection, data-to-prediction and prediction-to-delivery latency measurement, CPU/memory limits, separate from
  the 30-min scanner. Predictive BUY/SELL/FLIP and three-line Telegram: NOT STARTED beyond monitors.

## Next executable steps (in order)
1. Verify Road90ShadowScan heartbeat (first pass). If failed, read the heartbeat and the run log, fix, commit with exit-code check.
2. Build the low-latency worker (research_road90_lowlatency.py): one process, per-second fast features from the live book
   (no model), async slow forecasters in a thread pool with stale rejection, timing per stage, heartbeat.
3. Predictive BUY/SELL/FLIP: each stays explicit ABSTAIN until its own validated label/holdout exists.
4. Three-line Telegram formatter behind the closed validation gate (delivery pipeline predictive gate stays closed).
5. Add labels for remaining targets only with registered definitions (research_road90_labels) and horizon matching.

## Rules
- Every commit: run the affected tests, check pytest exit code, commit only if 0.
- Never delete logs; use unique run IDs. Never overwrite registrations.
- Protected windows: a row is usable only if its full context [t-130 s, t] and outcome [t, t+120 s] clear all windows.
