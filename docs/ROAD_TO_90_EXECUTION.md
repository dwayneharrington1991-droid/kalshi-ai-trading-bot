# ROAD TO 90 — persistent execution queue (branch integrate/road90-codex-chain)

Each assignment is split into subtasks. The Stop hook counts UNCHECKED subtasks (`- [ ]`) as executable work.
A subtask may be excluded only when it carries a tag naming the exact unavailable input:
  `[AWAITING DATA: <named input>]` or `[BLOCKED: <named obstacle>]`.
Labels on assignment headers are informational only. Previous completion notes are kept below each section.

## 1. Recorder and infrastructure (verified)
- [x] Read-only Kalshi WebSocket recorder, Ed25519 auth, live run 156,967 messages, zero gaps (`scripts/research_road90_ws_recorder.py`).
- [x] Nonblocking discovery as its own task (tested with a 3 s blocking listing).
- [x] Venue open/close metadata recorded per market.
- [x] Single-instance supervisor with lock file; logon task `KalshiResearchRecorderSupervisor` (Limited, current user).
- [x] Market-message heartbeat watchdog (periodic log records do not count as progress).
- [x] Gap path forces reconnect with an invalidation record; reconnect resubscribes from fresh snapshots (2 offline tests).
- [x] Disk-floor stop, checked at session start (offline test).
- [x] Silent-feed test: a stub child that never reports market messages is killed and restarted by the watchdog; a healthy stub is not restarted; a transient unreadable heartbeat keeps the last good value; STOP ends a healthy running child promptly (5 tests, `tests/test_research_road90_supervisor_watchdog.py`). Defects found and fixed: (a) a transient read error fell back to the start time and killed a healthy recorder (measured: 1 fallback in 224 reads under concurrent rewrites); (b) STOP was checked only after the child exited, so a healthy recorder could run up to 12 h after STOP. The desktop supervisor runs the old code until its next restart; restart is not yet performed.
- [ ] Live gap exercise: confirm on the live recording that a gap, when it occurs, produces an invalidation record and a reconnect. [AWAITING DATA: a live Kalshi sequence gap event; none has occurred in the 11 recording files scanned]
  - Scan result: 0 `gap_invalidated` records. 3 `reconnect` records, all `stalled: no market messages` (watchdog path, not sequence gap), each followed by `connecting` and resubscription (`connected` 9, `rotation_subscribe` 18). Offline gap path remains covered by the 2 gap tests. Eight recording files end without a gzip trailer (EOFError after the last complete record); the scanner keeps all records before the error. Not forced: a gap cannot be induced on the live feed without disrupting it.

## 2. Dataset and reconstruction (verified)
- [x] Order-book reconstruction (6 tests).
- [x] Causal converter: both sides, bands 20–65¢ and 35–45¢, +5..+40¢ targets, 120–300 s horizons, venue timing (13 tests).
- [x] Reason-coded accounting of every excluded candidate.
- [x] Prior 120 s bid high, low and range features.

## 3. Stop gate and execution control
- [x] Stop hook live-verified (log shows block with next item).
- [x] Hook counts unchecked subtasks and ignores header labels (see `.claude/hooks/road90_stop_gate.py`).
- [x] Hook test: unchecked subtask makes the gate block; all checked makes it allow; a header label alone does not (5 tests, `tests/test_road90_stop_gate.py`).

## 4. Neural architectures (DeepLOB, TLOB, LiT, LOBERT, causal TCN, gated GRU, causal attention)
- [x] Audit: all seven are defined in `scripts/research_engine_c.py` (`build_models(W)`). They need PyTorch, which is NOT installed in the research venv. Input is a (W, 10 levels, 5 channels) depth tensor at 1 s spacing built from spot-venue `book_levels` rows (Coinbase/Kraken by default), not Kalshi books; labels are mid-direction, not target touches.
- [x] Install the CPU build of PyTorch into the research venv and verify `build_models` instantiates all seven architectures with a dummy (W, 10, 5) input. Evidence: torch 2.15.0+cpu; all seven (deeplob_lite, tlob_lite, causal_tcn, lit_lite, lobert_lite, gated_gru, causal_attn) return output of shape (2,) for a (2, 100, 10, 5) input.
- [x] Compatibility: define a Kalshi 10-level, 5-channel tensor from the reconstructed YES/NO books, with receipt-time alignment at 1 s (`scripts/research_road90_tensor.py`, 5 tests). Channels: bid px, log1p bid size, ask px (1 − NO bid), log1p ask size, mid log-return x1e4. Level i = i-th best YES bid and i-th lowest YES ask; missing levels zero-padded and counted; stale (>2 s) or one-sided states invalidate the window, as in the engine. Real-data check: one 100x10x5 window built from 400,000 replayed records of one market (399,485 two-sided states). Only one market in that span, so this is a construction check, not a coverage measurement.
- [x] Label adapter: touch labels feed the engine's single-logit binary head; unresolved candidates are excluded, never counted as 0 (`scripts/research_road90_labels.py`, 3 tests with the tensor suite). Mismatch recorded in code as a note and checked on synthetic cases only; the empirical comparison of the two labels on real data is not yet run and is not claimed.
- [x] Top-of-book variant (development only): all seven trained on a 1-level tensor from the dev bundle's `ub`, `ua`, `ubs`, `uas` columns, padded to 10 levels (`scripts/research_road90_topbook_train.py`). YES-side candidates; chronological split 57 train / 25 test markets; 342 train and 177 test windows; test base rate 0.203 (about 36 positives). Test AUC: deeplob_lite 0.475, tlob_lite 0.595, causal_tcn 0.440, lit_lite 0.450, lobert_lite 0.532, gated_gru 0.608, causal_attn 0.535. Baselines on the same test rows: momentum_60s 0.539, entry-ask price-only 0.357. Standard error at this sample size is about 0.05, so no architecture is distinguishable from chance or from the momentum rule. causal_attn reaches training loss 0.36 on 342 windows, a sign of overfitting. Not the 10-level input, not evidence for the 10-level architectures.
- [ ] 10-level training: [AWAITING DATA: multi-day recorded depth windows with venue close times; the recordings hold about 1.7 h and only a few markets]
- [x] Evaluate each variant against the price-only and momentum baselines on the same holdout; record AUC, calibration and net (`scripts/research_road90_topbook_eval.py`, development only). AUC as above. Calibration (Brier, 5-bin ECE): model Brier 0.162 to 0.168 against 0.162 for the constant base-rate forecast (p(1−p) at base rate 0.203, derived), so no model beats the constant. Fixed 180 s hold net, buy at entry ask and sell at the observed bid 180 s later, after the repository fee on both legs, one contract: all 177 candidates −6.74¢ mean; momentum rule (64) −8.19¢; price-only entry ≤ 0.45 (100) −6.92¢. No model gives probability ≥ 0.5 on any test window, so the model-selected net is undefined (n = 0). Caveats: 36 positives; fee formula unverified against the official schedule; this is a fixed-hold policy, not the touch label.
- [x] Integrate each as an inference-ready component that reads only decision-time features (`scripts/research_road90_inference.py`, 10 tests with the all-architecture no-lookahead check and the stale-input refusal). Evidence: appending states received after the decision time leaves the output unchanged for all seven architectures. Limitation: no trained weights are loaded; the training runs did not save checkpoints.
- [x] Save and reload a registered checkpoint for each architecture (weights, normalization statistics and the training run's fingerprint), then verify the reloaded predictor reproduces the training-run outputs on a fixed window (`scripts/research_road90_checkpoint.py`). Evidence: seven checkpoints written to ~/.kalshi-research/checkpoints/road90_topbook_dev (not committed); manifest with SHA-256 per file and the bundle fingerprint (69ad0f41…) committed at research_artifacts/checkpoints/road90_topbook_dev_manifest.json. Fresh-process `--verify`: all seven OK (reloaded reference probability matches the saved value within 1e-6). Development-only variant; checkpoints are not evidence of predictive skill.
- [ ] Independent validation of any architecture: [AWAITING DATA: a registered fresh non-overlapping cohort with venue close times and at least several days of 35–45¢ candidates].

## 5. Engines A–K and MASTER
- [x] Inventory Engines A–K: outputs, versions, required inputs, timestamps (`docs/ENGINE_INVENTORY.md`). Evidence: each source file checked in this worktree with line count and last commit; status is from the 2026-12-02 status doc. Gaps stated in the document: engine H has no module identified by name; engine J has no module and no registered study; engine F's regime module is not identified; several module names in the status table are stale.
- [x] Define the engine output interface (schema with receipt timestamps and version), in code, with tests (`scripts/research_road90_engine_interface.py`, 13 tests). Validation refuses unknown engines, empty versions, malformed digests, probabilities outside [0,1], probabilities on abstentions, abstentions without reasons, inputs received after the decision, and emission before the decision. Limitation: no existing engine emits this record yet; adoption is a separate subtask.
- [x] Adopt the interface, engine A, adapter: `scripts/research_road90_engine_a.py` scores with the frozen XEX-CHART2 coefficients (LF-normalized digest verified against the production pin 22f6b5a2…; corrected from a raw-byte pin on 2026-12-11), emits EngineOutput, abstains when every feature is missing. 6 tests use the real model file with synthetic feature values. Discrepancy recorded: the model JSON's `call_threshold` is 0.1156; the frozen study's BUY threshold is 0.70. The adapter emits probabilities only and applies neither.
- [ ] Adopt the interface, engine A, real-window validation: run the adapter on a real per-second Coinbase window [AWAITING DATA: `orderbook_research.sqlite3` (Coinbase per-second rows), which is on Oracle and not on this machine].
- [x] Adopt the interface, engine B, adapter: `scripts/research_road90_engine_b.py` scores the frozen TOXICITY model (four signed VPIN features, cb/kr, 60 s and 300 s) and emits EngineOutput. Staleness abstains when the newest flow row is older than the export's MAX_ROW_AGE_S (2.0 s, imported from export_orderflow_records). All-missing features abstain. 6 tests with the real model file and synthetic features. Pinned digest 02df9a18… is the production LF-normalized pin (= scalp_opportunity.MODEL_SHA); corrected on 2026-12-11 from a raw-byte pin 4153e3e7… that would have refused the production file.
- [ ] Adopt the interface, engine B, real-data validation: run the adapter on real flow rows [AWAITING DATA: `orderbook_research.sqlite3` (Coinbase/Kraken per-second rows) on Oracle, not on this machine].
- [x] Adopt the interface, engine C: `scripts/research_road90_engine_c_adapter.py` emits EngineOutput from the saved top-of-book DEVELOPMENT checkpoints (all seven), digest = checkpoint file SHA-256 from the manifest, version carries the scope and fingerprint, stale windows abstain. Nine tests on real dev-bundle reference windows: each reproduces its training-run probability within 1e-6 and validates; stale input abstains; a tampered checkpoint is refused. Scope: these are one-real-level padded variants, NOT the 10-level depth models, and carry no evidence of skill. The 10-level engine C needs the multi-day recorded depth named in its training subtask.
- [x] Adopt the interface, engine D: `scripts/research_road90_engine_d.py` emits EngineOutput from zero-shot Chronos-Bolt tiny (cached weights, loaded offline; model_digest = SHA-256 of model.safetensors). P(mid rises in 180 s) is derived by inverting the model's quantile curve at the last mid, clamped to 0.05–0.95; the version string marks it quantile-derived and uncalibrated. Short context abstains. 4 tests on a REAL dev-bundle Kalshi mid series: valid output, determinism, short-context abstention, weights digest. Limitations: only Chronos-Bolt tiny is adapted (chronos-2, bolt-small, TiRex and TimesFM 2.5 are cached but not adapted); the 180 s horizon exceeds Chronos's recommended 64 steps and the library warns of degraded quality; `chronos-forecasting` was installed into the research venv for this (no cost).
- [x] Adopt the interface, engine E, adapter: `scripts/research_road90_engine_e.py` emits EngineOutput from the frozen SCALP2-P target-hit models (the live scanner's 2–5 minute forecast; horizons 120 s and 240 s). The model file's digest equals the service's pinned TP_MODEL_SHA (89b70a76…); the adapter refuses any other file. Scoring equals `smart_scalp_service.tp_predict` (test imports the service and compares). 5 tests pass. Real dev-bundle market run uses PARTIAL coverage: only ask, spread, returns and a 5-second change are derivable from the bundle; the rest enter as missing indicators, so that output is not the live scanner's forecast. `research_lower_price_scalps.py` trains models per run and `research_scalp_exits.py` is exit logic, so neither emits a frozen forecast; the adapter uses the frozen file the live scanner uses.
- [ ] Adopt the interface, engine E, full-coverage real-market run: [AWAITING DATA: the 28-feature live state for a real market, which needs `orderbook_research.sqlite3` on Oracle and is not on this machine].
- [x] Path mismatch, for the owner's review (not changed here; verified: `smart_scalp_service.py` line 105 resolves to `scripts/logistic_target_hit.json`, which is absent from this worktree's scripts folder, and the file exists only at `research_artifacts/scalp2/`): `smart_scalp_service.py` loads `scripts/logistic_target_hit.json`, but this worktree keeps the file at `research_artifacts/scalp2/logistic_target_hit.json`; the production layout must place it beside the service.
- [x] Adopt the interface, engine F: `scripts/research_road90_engine_f.py` measures coverage read-only from the derivatives store and emits EngineOutput with input receipts per venue-instrument (newest snapshot at or before the decision). Abstains `insufficient_history` below 5 days, and `no_registered_model` above 5 days because no derivatives probability model is registered. 4 tests, including the REAL local snapshot `research_r3/fit/derivatives.sqlite3` (1.17 days, 23,517 rows, 3 venue-instruments): abstains insufficient_history; receipts never exceed the decision. Limits: the Oracle store (`~/dual-ai-alerts/derivatives/derivatives.sqlite3`, collecting since 2026-12-02) was NOT read here, so its current span is unverified; no funding, OI or basis feature is scored.
- [ ] Adopt the interface, engine F regime part: [BLOCKED: no regime module identified in this worktree; the status table's research_regime.py does not exist]
- [x] Adopt the interface, engine G, adapter: `scripts/research_road90_engine_g.py` pairs signals to exits exactly as research_scanner_calibration.py does (signal_id; outcome = net after fees > 0) and emits a Platt-calibrated probability. MIN_SCORED = 200 is a chosen gate, not validated: below it the output abstains `insufficient_calibration_sample`. 5 tests on a SYNTHETIC ledger with the module's events schema: pairing, gate, Platt recovery of a known mapping, monotonicity, empty ledger. The live shadow count was 91 scored for XEX-TOX per the 2026-12-02 status doc, below the gate, so the live output would abstain.
- [ ] Adopt the interface, engine G, real-ledger test: [AWAITING DATA: the `events` table of `~/dual-ai-alerts/scalp/scalp.sqlite3` (SHADOW_TOX / SHADOW_CHART2 signal and exit rows), which is on Oracle; the local research ledgers under research/err/ have no events table].
- [ ] Adopt the interface, engine H: [BLOCKED: no engine H module identified by name; a module must be located before adoption]
- [x] Adopt the interface, engine I, cross-venue adapter: `scripts/research_road90_engine_i.py` reads the real capture `research_r3/fit/xvenue.sqlite3` read-only (154,752 one-second rows over 28 h; Binance.US, Bitstamp, OKX; max_lag column) and computes per-venue receipt times, ages, 1 s and 2 s returns. Emits EngineOutput with venue receipts; always abstains (`no_registered_model`, or `no_fresh_venue` when all venues are older than 2 s). 4 tests on the real capture: three venues with receipts; only rows at or before the decision are used; valid abstention with receipts; stale venues abstain.
- [ ] Adopt the interface, engine I, crossmarket part: `crossmarket_service.py` (cross_seconds: Coinbase/Kraken/Kalshi product rows) is not adapted yet; needs its real capture [AWAITING DATA: `~/dual-ai-alerts/crossmarket.sqlite3`, not on this machine].
- [ ] Adopt the interface, engine J: [BLOCKED: no engine J module and no registered study; nothing to emit]
- [x] Adopt the interface, engine K, adapter: `scripts/research_road90_engine_k.py` re-implements the FLIP-K2 logistic fit with its parameters returned (the module returns only a closure), freezes them with a SHA-256 digest over canonical JSON, verifies the digest on load, and emits EngineOutput with that digest. 4 tests: the fit equals `research_flip_k2.fit` exactly on the same data; freezing round-trips and tampering is refused; the output carries the digest; a missing flow feature abstains. Important: NO frozen FLIP-K2 model exists. `research_artifacts/hznp/flip_k2_dev.json` is a results report with no coefficients, so it is not a model digest. The tests freeze a model fitted on synthetic data only.
- [ ] Adopt the interface, engine K, real-market fit and freeze: [AWAITING DATA: FLIP1-style development checkpoint rows plus the last-two-minute quotes database and the Coinbase/Kraken order-book rows. None are on this machine; the rows and databases are on Oracle]. Once available: fit on the first 60% of markets by close, freeze, then emit on a real market.
- [x] Adopt the interface, MASTER, row adapter: `scripts/research_road90_master_adapter.py` emits one EngineOutput per engine per side per recorded row: tox→B, chart2→A (both with production LF-normalized digests), receipt = the row's ts. Real file `handoff/master_shadow_20261205.jsonl`: 6,637 rows → 26,548 records: 24,174 probabilities; 1,150 abstentions (engine_score_missing); 1,224 abstentions (stale_quote). Skipped and counted, not emitted: mom (10,412 scores; a fixed momentum transform, "not calibrated") and flow (13,272 scores; a linear map of signed flow). Limits: emitted_at equals the row time (the row records no emission time); no MASTER combined probability is produced here. 4 tests on real rows.
- [x] Individual evaluation of each engine that can run on the dev bundle; record which cannot and why. Script: `scripts/research_road90_engine_eval.py`; output `~/.kalshi-research/engine_eval.json`. DEVELOPMENT ONLY, not independent. Same holdout as the top-of-book study: 177 YES-side candidates (36 touches, 141 non-touches). Label: touch of entry+25c within 180 s. Baselines: momentum_60s AUC 0.539; entry-ask price-only AUC 0.357. Results: engine E (frozen SCALP2-P, h120, partial features) AUC 0.653 on all 177 (SE ~0.054; ask_chg5 and the 20 micro/book features missing; label is not E's native target; not corrected for multiple comparisons). Engine D (Chronos-Bolt tiny) AUC 0.495 on 69 of 177 rows with a complete 300 s context (19 positives), the rest abstain; far too few positives to judge. Cannot run on the bundle, with reasons: A (needs per-second Coinbase rows, Oracle only); B (needs executed-volume VPIN for Coinbase/Kraken, absent); F (needs derivatives snapshots; local store 1.17 days); G (needs the scanner ledger's events, Oracle); I (needs cross-venue prices, absent); K (needs FLIP1 checkpoint rows and last-two-minute quotes, absent); H (no module identified); J (no module, no registered study). Correction made during this check: an earlier run scored D with a constant 0.5 placeholder, which gave a meaningless AUC of 0.5; that is removed, and engines now abstain instead of scoring placeholders.
- [x] MASTER causal combiner, fixed-weight scope: `scripts/research_road90_master_combiner.py` combines matched same-market, same-side, same-horizon EngineOutputs at one decision time, by weighted logit average with caller-supplied fixed weights. It refuses lookahead (a receipt after decision_t) and mixed outcomes or horizons. It drops inputs older than 2 s. It abstains when fewer than 2 fresh inputs remain (insufficient_fresh_inputs) or when the fresh probabilities span more than 0.25 (engines_disagree). The output is EngineOutput with engine_id MASTER and a digest of its parameters. 8 tests, including a logit-weighting check and real recorded rows. On all 13,274 real row groups: 11,845 probabilities, 1,242 coverage abstentions, 187 disagreement abstentions, no lookahead. NOT done here: the weights are not learned. Weights are fitted only on data that precedes the scored period, not on the outcomes being scored; the combiner itself never fits them.
- [x] MASTER online forward-only weight update, mechanism: `scripts/research_road90_master_online.py`. Hedge (multiplicative weights, ETA 0.5, floor 0.05). Each outcome is queued at its resolution time and applied only to decisions at or after that time, so a decision at t never sees an outcome resolved after t. Each applied update is appended to a hash-chained trail; `verify()` detects any altered entry, and reloading the trail reproduces the state exactly. 6 synthetic tests pass: the good engine gains weight; an outcome is not applied before its resolution time; an outcome resolved before its decision is refused; decisions must be time-ordered; tampering is detected; replay is exact. Found and fixed during this work: the first version refused any outcome resolved after its own decision, which blocked every real update; the design now queues instead.
- [ ] MASTER online weight update on real outcomes: [AWAITING DATA: resolved settlement or touch outcomes for the master_shadow markets. The 231 master_shadow tickers in handoff/master_shadow_20261205.jsonl have zero overlap with the 107 dev-bundle tickers, and no resolved outcome file for them exists on this machine]. Run the mechanism over the real rows once the outcome ledger is present.
- [x] Ablation on the dev bundle, runnable engines only (D, E): `scripts/research_road90_ablation.py`; output `~/.kalshi-research/ablation.json`. DEVELOPMENT ONLY. On 69 matched rows (19 touches): E alone AUC 0.636, Brier 0.252 (strongest single model); D alone AUC 0.495, Brier 0.392; MASTER with both (bare logit average) AUC 0.507, Brier 0.214; constant base-rate Brier 0.200. Conclusion: MASTER does not beat the strongest single model on ranking (0.507 vs 0.636). Its lower Brier than E comes from shrinkage toward the base rate, not skill: it is still worse than the constant predictor. Removing E leaves D alone; removing D leaves E alone, and the gated combiner abstains for every row with one input. Underpowered (SE of AUC ~0.1 at 69 rows).
- [ ] Ablation across the full engine set: [AWAITING DATA: resolved outcomes and matched scores for at least three runnable engines (A, B and F/G/I/K as available). Only D and E run on the dev bundle; the rest need the Oracle data listed in the engine evaluation]. Run the same harness once three or more engines produce matched rows.
- [ ] Evaluate MASTER on the dev-bundle holdout against the baselines.

## 6. Live inference pipeline
- [ ] Feature parity check: confirm the live recorder's book-derived features equal the converter's features on the same messages (replay test).
- [ ] Read-only inference runner that takes a decision-time snapshot and emits a research prediction record (no alert, no order).
- [ ] Tests with fixtures (software only).
- [ ] Run the inference runner over the recorded data by replay and confirm no lookahead.

## 7. Telegram research transport
- [ ] Investigate the existing authorized desktop delivery mechanism; record what is available without touching Oracle production configuration.
- [ ] Transport adapter with dry-run as the default; send only when explicitly enabled for research messages.
- [ ] Operational tests with a mock transport: routing, formatting, deduplication, stale-data suppression, delivery latency measurement.
- [ ] Live delivery test: [AWAITING DATA: an eligible trained model whose research predictions are approved for shadow delivery].

## 8. SELL timing (extend to both sides, all bands, targets and horizons)
- [x] Simulator for YES side at 36–45¢, +25¢, 180 s (3 tests).
- [ ] Extend to UP and DOWN, all entry bands, all targets (+5..+40¢), all horizons (120–300 s), using the converter's mirrored book.
- [ ] Compare fixed-time, target-then-fixed and deterioration exits on matched candidates, after fees, per cell.
- [ ] Report sample sizes per cell and mark cells below the minimum as insufficient.

## 9. Execution realism
- [ ] Liquidity model: consume only observed size at the entry and exit prices; record partial fills and missed fills.
- [ ] Slippage model from the observed book walk, stated as an assumption.
- [ ] Reaction delays of 3, 5, 10 and 15 s: replay each exit with the price observed after the delay.
- [ ] Fees: repository formula, one contract, with the rounding assumption recorded; official schedule verification is not claimed.

## 10. Executed trade data
- [ ] Diagnose the trade subscription: confirm the subscribe command is accepted on the trade channel, over a window containing known trade activity.
- [ ] Verify executed-trade fields (price, count, taker side, timestamp) from a captured message.
- [ ] Add CVD only after the fields are verified; do not derive CVD from order-book deltas.

## 11. Cross-exchange and remaining professional scalp detectors
- [ ] Inventory available Coinbase and Kraken data in the repository and on Oracle (read-only, no heavy queries).
- [ ] Lead-lag analysis of external price moves against Kalshi repricing, with receipt-time alignment.
- [ ] Remaining detectors: liquidity sweep, order-book absorption, buy-wall and sell-wall depletion, volatility expansion, settlement-target acceleration. Each with a matched baseline.

## 12. Scoreboard and outcome ledger
- [x] Outcome ledger, append-only and digest-checked (6 tests).
- [x] Scoreboard counting with unresolved in the denominator.
- [ ] Before-and-after table generator that reads only ledger records and baseline definitions.

## 13. Codex and Copilot recovery
- [ ] Inspect accessible Codex and Copilot branches and PRs; record each unfinished assignment and its last commit.
- [ ] Recover verified work into this branch; reimplement missing eligible functionality from the requirements.
- [ ] Record any inaccessible workspace with the exact missing file names.

## 14. Persistent eligibility process
- [ ] Script that checks for new recorded data meeting a registered eligibility rule (venue timing present, no gaps over threshold, not overlapping protected windows) and runs approved evaluations.
- [ ] Authorized desktop supervision of that script, with the same single-instance and emergency-stop controls.

## 15. Verification and CI
- [ ] Run the focused research test suites and record counts.
- [ ] Run the full repository test suite; record failures and fix regressions.
  - Run 2026-12-11 (`--continue-on-collection-errors`): 2,206 passed, 65 failed, 47 errors, 76 skipped, 609 s. All 45 collection errors are `fcntl` (POSIX-only) imports. No ROAD TO 90 research test fails. Failures are in production and operations modules (Oracle deployment, dashboards, signals, upgrades, verification); each failure's cause is NOT individually diagnosed yet. Full list in the run's summary file (not committed).
- [ ] Exact-commit hosted CI on the final commit of each section.

## 16. FLIP WARNING — extreme anticipatory reversal intelligence (command 90146)
Research-only until independently validated. Live Telegram delivery remains gated behind validation and explicit authorization.
- [ ] Price-increment and liquidity audit: derive the venue tick size and the executable quantity at each price from the recorded books, so the unified warning covers 0.1%, 0.5%, 1%, 2%, 3%, 5%, 10% and higher levels only where real ticks and depth exist.
  - Observed so far (9 recording files, 5,136,043 records, 279 distinct prices): steps of 0.001 (198 occurrences, near the extremes) and 0.01 (80). Depth per level: 10th/50th/90th percentile 1,026 / 5,497 / 40,239 contracts. The official tick schedule is NOT verified; the executable quantity per price is not yet mapped.
- [ ] Unified FLIP WARNING schema: one message format for all price ranges, with side, current executable price, executable size, window (final 120 s or 60 s), and the reversal condition that fired. Refuses missing inputs.
- [ ] Extreme low-price research track, kept separate from ordinary reversals behind the scenes: measured on its own cohorts, never merged in the statistics.
- [ ] Detector for developing reversals in the final 120 s and 60 s, both UP and DOWN, using only decision-time book and trade-free features; a low contract price alone must not trigger it (test that case explicitly).
- [ ] Lead-time measurement: time from warning to the first significant contract-price move, recorded per event.
- [ ] Delivery-latency measurement: time from recorder receipt to warning emission, using the existing heartbeat timestamps.
- [ ] Immediate emission path: warnings fire on detection and do not wait for scheduled scans, candle closes, scalp calls or positions; tested with a mock transport.
- [ ] Evaluation of false alarms, missed reversals, actual reversal probability and subsequent contract-price movement against the matched baselines, on recorded data only.
- [ ] Insufficient-sample reporting per price range and per window; cells below the minimum are reported as insufficient.
- [ ] Engine K, MASTER AI, neural-network, order-flow and cross-exchange requirements from earlier commands are preserved as sections 4, 5, 10 and 11 and remain unchanged.
- [ ] Live FLIP WARNING test: [AWAITING DATA: a validated FLIP detector and an explicit authorization to deliver research warnings to Telegram].

## 17. Command 90148 — continuation (new subtasks; preserved, not yet executed unless marked)
- [x] Engine A threshold discrepancy resolved by reading the code (no production change): the model JSON `call_threshold` (0.1156) is the 60th percentile of |p−0.5| on the training set (`research_xex.export_model`), a coverage gate. The live Engine A BUY floor is the explicit `FLOOR = 0.70` in `scripts/scalp_opportunity.py` (line ~229), matching the frozen study; that code never reads `call_threshold`. The adapter likewise ignores it. Frozen artifacts unchanged.
- [ ] Baseline comparison for the 74 failing test files: run the suite at the unmodified base commit 1b20b52 (worktree `wt-base-1b20b52`) and compare the failure lists. Pre-check done: none of the 74 failing files was changed by this branch (`git diff 1b20b52 HEAD`).
- [ ] Recover or implement Engine H (no module identified): locate or define the settlement-minute model with official outcomes, then adapt.
- [ ] Recover or implement Engine J (no module, no registered study): define a registered anticipation study first, then adapt.
- [ ] Engine F regime: implement the regime features (range extremes, momentum x volatility) on the real local snapshots and adapt.
- [ ] Engines F and I real predictive models: train a registered model on eligible data and evaluate against baselines; an always-abstaining adapter is not a completed engine. Blocked on eligible multi-day data (see item 2).
- [ ] Obtain eligible Oracle research datasets through existing read-only access using a consistent snapshot (order-book, executed-flow, derivatives, calibration, crossmarket). Never run heavy queries on production.
- [ ] Engine D remaining architectures: Chronos-2, Chronos-Bolt small, TiRex, TimesFM 2.5. Investigate supported horizons (Chronos recommends at most 64 steps).
- [ ] Improve the seven neural networks: overfitting, feature quality, calibration, label definition, class imbalance, chronological market-level evaluation; both UP and DOWN; all approved targets and horizons.
- [ ] MASTER AI: matched prediction targets per engine, calibrated reliability, engine weighting, abstention, individual contribution tests. Never average probabilities of different outcomes or horizons.
- [ ] Live inference, continuous scanning, intelligent SELL monitoring, realistic execution modeling (fees, slippage, liquidity, reaction delay), outcome scoreboard.
- [ ] Telegram research transport for SCALP CALL, SELL WATCH and FLIP WARNING, research-only, gated on model eligibility. Operational tests with a mock transport first.
- [ ] Command 90145 anticipatory reversal detection over the whole market at 5, 10, 15, 20, 30, 45, 60 and 120 s warning horizons, separating anticipated from confirmed reversals.
- [ ] Command 90146 extreme reversals down to 0.1¢ where executable, prioritizing the final 60–120 s; qualified warnings sent immediately.
- [ ] Engine E model artifact path mismatch: resolved in isolated research only; production file placement remains the owner's decision.
- [ ] Review and recover outstanding Codex and Copilot work from accessible branches (30+ `origin/codex/*` branches are visible; none reviewed yet).
- [ ] Verify exact-commit Linux CI for the final commit of each section.
- [ ] Persistent research runner: re-evaluate dataset eligibility and execute approved experiments when new data qualifies, under the same retry bound and emergency stop.

## Protected studies
- BIDSHADOW-2 and MASTER v1 untouched.

## Session control
- Emergency stop: create `.claude/ROAD90_STOP`. Retry bound 40.

## Completed-work notes (kept)
- Trade channel probe: subscription acknowledged, no trade messages in about 80 s on one open market. Not verified.
- Dev-bundle baseline: AUC 0.47–0.48 on the holdout (development only, negative).
- Setup detectors: momentum continuation gap about +3 to +7 points, roughly equal to the momentum rule; no detector beats it; no multiple-testing correction.
- SELL timing: six entries in the 36–45¢ band on the holdout; sample insufficient.
- Dev bundle: `handoff/dev_bundle_20261205/kalshi.jsonl.gz`, 107 markets, sha256 69ad0f41be42a3ff…; r3 fit quotes 112 markets, sha256 fbd8dc25e0390845…. Development only.
- Reproduce tests: `PYTHONPATH=scripts python -m pytest tests/test_research_road90_*.py`.
