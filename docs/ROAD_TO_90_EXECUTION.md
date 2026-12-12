# ROAD TO 90 — persistent execution queue (branch integrate/road90-codex-chain)

Status legend: VERIFIED COMPLETE | IN PROGRESS | READY TO EXECUTE | BLOCKED (reason) | AWAITING DATA

## Infrastructure
- VERIFIED COMPLETE — Read-only Kalshi WebSocket recorder with Ed25519 auth (`scripts/research_road90_ws_recorder.py`). Live run: 156,967 messages, zero gaps, both channels acknowledged.
- VERIFIED COMPLETE — Nonblocking discovery (task-based; tested with a 3 s blocking listing).
- VERIFIED COMPLETE — Venue open/close metadata recorded per market.
- VERIFIED COMPLETE — Single-instance supervisor with lock file and logon task `KalshiResearchRecorderSupervisor` (Limited, current user).
- VERIFIED COMPLETE — Market-message heartbeat watchdog (periodic log records no longer count as progress). Tested only by restart; a dedicated silent-feed test is still needed.
- VERIFIED COMPLETE (offline; no live gap has occurred yet) — Gap path forces reconnect with an invalidation record, and reconnect resubscribes all markets from fresh snapshots (`tests/test_research_road90_recorder_gap.py`, 2 tests).
- VERIFIED COMPLETE (offline) — Disk-floor stop: writes low_disk and stops without deleting; first check now runs at session start. Live recorder picks this up at its next restart (`tests/test_research_road90_disk_and_formatter.py`).
- VERIFIED COMPLETE — Reason-coded accounting: every excluded candidate is counted by reason and side (13 dataset tests, commit 8ec0928).

## Dataset and reconstruction
- VERIFIED COMPLETE — Order-book reconstruction, 6 tests (`scripts/research_road90_book.py`, `tests/test_research_road90_book.py`).
- VERIFIED COMPLETE — Causal decision converter, both sides, bands, +5..+40¢ targets, 120–300 s horizons, venue timing; 12 tests across book and converter (`scripts/research_road90_dataset.py`).
- VERIFIED COMPLETE — Reason-coded candidate accounting (dataset audit counts).
- BLOCKED — Executed trade flow / CVD: the recorder subscribes to orderbook_delta and ticker only. Trade-channel subscription is not yet verified and is not added.

## Predictive components (none trained or live)
- AWAITING DATA — Baseline on the recorded 35–45¢ candidates (needs days of data; the dev-bundle baseline above is done).
- VERIFIED COMPLETE — Outcome ledger: append-only, digest-checked, outcomes refused before horizon, unresolved kept in denominator (`scripts/research_road90_ledger.py`, 6 tests).
- VERIFIED COMPLETE (dry-run only, nothing sent) — SCALP CALL / SELL WATCH formatter (`scripts/research_road90_alerts.py`). Refuses missing inputs; never presents a target as confidence.
- VERIFIED COMPLETE (software) / EXPLORATORY (evaluation) — Setup detectors with baselines (`scripts/research_road90_detectors.py`, 5 detector rules plus base-rate and momentum-rule baselines; 18 tests with the converter and book suites). Dev-bundle holdout (not independent): momentum continuation hit rate exceeds not-fired by +3 to +7 points in all four settings, about the same as the simple momentum rule; failed breakout gap is present at 180 s only; sweep recovery shows no gap; compression fires on 6 candidates. No detector is shown to beat the momentum baseline, and no multiple-testing correction is applied.
- BLOCKED — Existing neural architectures (DeepLOB, TLOB, LiT, LOBERT, TCN, GRU, attention): need an eligible high-resolution training set; a compatibility check against Codex's training utilities is not yet done.
- BLOCKED — MASTER coordination: needs forward-only engine outputs.
- BLOCKED — Codex `research_road90_sell_timing.py`: not found on any reachable branch; reimplementation not started.

## Directive assignments not yet itemized (added in this pass)
- VERIFIED COMPLETE (scoreboard function; no live predictions yet, so no before/after row can be measured) — `scoreboard()` in `scripts/research_road90_ledger.py` counts predictions, hits, misses, expired, unresolved and not-filled, with unresolved kept in the denominator.
- VERIFIED COMPLETE (software) / INSUFFICIENT SAMPLE (evaluation) — SELL timing simulator (`scripts/research_road90_sell_timing.py`, 3 tests): fixed-time, target-then-fixed, and 5¢ deterioration exits, after fees. The dev-bundle holdout has only 6 entries in the 36–45¢ band (33 markets), so no exit rule can be compared yet; the numbers printed are not evidence. Needs the recorded 36–45¢ data.
- CHECKED, NOT VERIFIED — Trade channel: subscription acknowledged; no trade messages observed in about 80 s total on the open market (ticker feed does show last-trade sizes, so trades occur). Executed-trade data and CVD are NOT added until a trade message is captured and its fields verified.
- BLOCKED — MASTER coordination: needs forward-only engine outputs with receipt timestamps; none exist for the recorder data yet.
- AWAITING DATA — Telegram SCALP CALL live shadow: needs an eligible market-trained model and matching live features; none exists. Dry-run formatter is done.
- AWAITING DATA — Live shadow observation (30–60 min) and before/after scoreboard on live predictions.
- BLOCKED — Codex research_road90_sell_timing.py: not found on any reachable branch; reimplementation covered by the SELL timing item.

## Session control
- VERIFIED COMPLETE — Stop gate `.claude/hooks/road90_stop_gate.py`, registered in `repo/.claude/settings.local.json` (local, excluded from git). Live firing confirmed: the session logged a block and the next queue item was named. Retry bound 40 and emergency stop `.claude/ROAD90_STOP` remain in force.

## Protected studies
- BIDSHADOW-2 and MASTER v1 untouched.

## Training data inventory (for the baseline)
- Development only, already examined; never independent evidence:
  - `handoff/dev_bundle_20261205/kalshi.jsonl.gz` — 107 markets, Dec 1 00:00Z to Dec 2 03:30Z, sha256 69ad0f41be42a3ff…, 8,215,538 bytes; quote rows, no outcome field.
  - `research_r3/fit/quotes/kalshi.jsonl.gz` — 112 markets, fit window Dec 8 00:00Z to Dec 9 04:00Z, sha256 fbd8dc25e0390845…, 9,549,305 bytes; outcome field empty.
- Fresh but not yet registered as an independent cohort: `~/.kalshi-research/recordings/` (genuine live Kalshi quotes, about 1.5 hours, one or more markets per file; labels require venue close times, which the recorder now records).
- Eligibility rule: a baseline may train only on development data, must report development-only status, and cannot be promoted without a later registered prospective window.
- Status: inventory VERIFIED COMPLETE.
- VERIFIED COMPLETE (development only, negative result) — Baseline on the dev bundle (`scripts/research_road90_baseline.py`), chronological 74/33 market split, +25 cent target: 180 s price-only AUC 0.474, price+momentum+size AUC 0.468 (test base rate 0.246); 300 s AUC 0.474 and 0.483 (base rate 0.372). No predictive skill on this development data. Candidates overlap within markets, so these are not independent tests.

## Reproduce
- Recorder self-test: `venv\Scripts\python.exe scripts\research_road90_ws_recorder.py --self-test`
- Tests: `PYTHONPATH=scripts python -m pytest tests/test_research_road90_book.py tests/test_research_road90_dataset.py`
- Supervisor: scheduled task `KalshiResearchRecorderSupervisor`; state in `~/.kalshi-research/` (never committed).
