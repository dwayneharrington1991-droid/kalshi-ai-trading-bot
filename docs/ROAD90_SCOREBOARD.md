# ROAD TO 90 completion scoreboard (command 90196)

Rule: a deliverable is COMPLETE only when implementation, integration, tests (pytest exit 0 recorded) and operational
verification all exist. "Software complete" and "validated" are separate columns. Nothing here claims accuracy.

| # | Deliverable | Software | Integration | Operational evidence | Status |
|---|---|---|---|---|---|
| 1 | Second-by-second live shadow scanning (UP and DOWN) | Fast path, incremental live tail of the growing recording (GzipTail), live runner scripts/research_road90_live_worker.py; 9 tests pass | CONNECTED to the live recorder file (1,134,075 ticks in 90 s, 0 rotations). No resident AI models in the worker yet | Run 90 s on the live feed: fast path p50 1.5 us, p99 5.4 us per tick; data lag last 1.96 s (p50 133 s is the initial backlog catch-up). Scheduled Road90ShadowScan remains a 30-min batch (~10 min per pass) | PARTIAL: feed connected; models not yet resident |
| 2 | Predictive BUY and SELL | SELL: band monitor only (sell_watch). BUY: none | Monitor only | none | NOT COMPLETE. No validated holdout exists; both must abstain |
| 3 | Anticipatory FLIP forecasting | flip_advance returns awaiting_data | none | Run 190: flip_advance awaiting_data x3 | NOT COMPLETE. Needs eligible held-out data |
| 4 | Three-line Telegram presentation | format_three_line (scripts/research_road90_delivery.py), 13 delivery tests pass | Not wired to any live record; predictive gate closed | Phone delivery of earlier synthetic messages confirmed by owner; no live send by design | SOFTWARE COMPLETE. Live use blocked by the validation gate |
| 5 | Automatic training, accuracy and profitability | Pipeline: eligibility, labels, holdout, registration; 39+ tests; synthetic lifecycle only | Scheduled Road90TrainingJob (10 min) and Road90TrainingRun (30 min) | Both exit 0, awaiting_data (no eligible labelled rows). After-fee profit NOT measured | SOFTWARE COMPLETE on synthetic fixtures. VALIDATION BLOCKED on eligible data |

## Data-dependent validation (blocked, not software)
- Eligible recordings and labelled rows for every target: none yet.
- Protected-window lookbacks: none registered, so training rows fail closed.
- Calibration, holdout accuracy and after-fee profitability: cannot be measured without the above.

## Remaining software to finish deliverables 1–3
1. Connect the worker to the live recorder feed and keep it running (1).
2. Build BUY and SELL forecasters that abstain without a validated holdout (2).
3. Build a FLIP detector that is scored on held-out data before any alert (3).


## Live measurement (90198), 150 s run on the live recorder file, four resident models, each in its own process
- Live ticks processed (messages received in the last 5 s only): 46,887 (~313 per second).
- Fast path per tick: p50 4.4 us, p99 19 us.
- Data lag (processing time minus receipt): p50 1.5 s, p99 4.3 s, last 0.39 s.
- Slow predictions: 53 ok; 14 stale-rejected; 56,349 skipped because the model was still busy; 131,128 abstained (insufficient context).
- Data-to-prediction (per model, median): TiRex 5.1 s, TimesFM 5.1 s, Chronos-2 3.2 s, Chronos-Bolt 2.6 s.
  These sit at or near the 5 s staleness limit, so many results are rejected or skipped. This is the current real-time bottleneck.
- Rollover: NOT yet verified (no market change observed in a 150 s window). Needs a run spanning a 15-minute boundary.
- Backlog replay speed (about 1.4 million messages per 150 s) is NOT real-time latency and is not reported as such.

## FLIP scoring defect (90204) — recorded before any accuracy is reported
- The v0 candidate records `side` = the contract whose executable ask ROSE (away_from). The v0 scorer counts a prediction
  CORRECT when that same contract's ask later falls by 2 cents (a fade of the spike).
- The product wording (90201/90202/90203 examples) is a rebound: a cheap contract (e.g. DOWN at 3 cents) appreciating
  toward a predicted target. v0 has no predicted target field, so v0 cannot measure target attainment at all.
- Therefore v0 results are DIAGNOSTIC ONLY. They are not FLIP accuracy, not target-hit accuracy and not economic results.
- v0 outcomes were observed before this defect was recognized. Under the protocol they must not be re-scored or the
  threshold changed to fit them. Any new definition applies only to predictions recorded after that definition is committed.
- Next: a v1 prediction record with an explicit predicted target and reversal direction, committed before scoring.

## FLIP v0 diagnostic rescoring (90204) — NOT FLIP accuracy
- Ledger: 7,245 raw prediction records = 2,415 candidate groups x 3 horizons; 1,595 unique (market, side, decision_t) groups.
  Hash chain verified before and after scoring. Original records untouched.
- v0 definition (defective, see above): correct = the same contract's executable ask falls by >= 2 cents after decision.
  Results per horizon (unique groups, 1,593 resolved): 10 s precision 0.743 (1184/1593); 15 s 0.836 (1331/1593);
  20 s 0.840 (1338/1593). Pre-cooldown 0.807 (3850/4770 records); post-cooldown 9 records, precision 0.333 (3/9).
- Control: a 2-cent executable fall from RANDOM decision times on the same data (no rise condition, 2,000 samples per horizon)
  occurs at 0.551 (10 s), 0.634 (15 s), 0.691 (20 s). The v0 precision sits above that base rate by roughly 15 to 21 points.
- None of this is validated accuracy: the definition does not measure the predicted rebound or target, the sample is one
  market-hour, and no after-fee economics were computed. Protected-window outcomes are NOT used for tuning.

## Correction (90206 session) — V1 live count
- Previously reported: "FLIP V1 11 candidates recorded". INCORRECT. Those 11 were V0 (`flip:candidate_recorded`).
- The V1 ledger `~/.kalshi-research/prospective/flip_v1.jsonl` does not exist. Live V1 candidates recorded: 0.
- Diagnostic: the newest recording holds 48,551 ticks with a side at or below 10 cents, but only in 1 of 2 markets seen.
  The V1 trigger also needs a rise of 0.5 cent in 5 s with the opposite side flat. Why it did not fire is not yet known.
- V1 prospective predictions: 0. V1 scored outcomes: 0.

## V1 trigger diagnostic (90207 session)
- Replay of the newest recording through the V1 trigger rule: 1,302,313 ticks; 13,513 trigger fires, all on the NO side,
  in two markets (KXBTC15M-26DEC121515-15: 1,319; KXBTC15M-26DEC121530-30: 12,194).
- Fire ages: first 1,838 s ago, last 974 s ago. Fires in the last 300 s: 0. The live V1 runs covered only the recent window,
  so they saw no trigger. The zero live count is consistent with a sparse, bursty trigger. No live bug is shown by this check.
- Implication: V1 records accumulate only during bursts. Live testing needs a longer window that contains such bursts.

## FLIP V1 first prospective result (90211 session) — tiny sample, no baseline yet
- Live 10-minute run (no models): 279,293 ticks, 0 rotations, one market (KXBTC15M-26DEC121600-00). V1 recorded 11 unique
  candidates (33 horizon records), all NO side, entry asks 0.7 to 9.5 cents, decisions 20:54:57 to 20:58:38 UTC.
- Ledger hash chain verified before and after scoring. Route: 11 suppressed by the closed gate, 0 sent.
- Scored with the predetermined V1 definitions (rescored after fixing a missing-file error in my setup; the first attempt
  had used books without their snapshots and wrongly showed all outcomes unresolvable):
  - 10 s: 1 attained, 10 incorrect. 15 s: 1 attained, 10 incorrect. 20 s: 1 attained, 9 incorrect, 1 unresolvable.
- Sample size 11 unique candidates. This is not statistically meaningful. No matched baseline has been computed yet.
- Market rollover: NOT verified (single market in this run).

## FLIP V1 prospective update after the 16-minute live run (90212) — still a tiny sample
- 16-minute run: 667,953 ticks, 0 rotations, data lag p50 1.8 s and p99 7.7 s. It spanned the 15-minute boundary:
  V1 recorded 6 candidates in market KXBTC15M-26DEC121615-15 after the earlier market (33 records) — rollover observed.
  Route: 2 suppressed by the closed gate, 0 sent.
- Cumulative V1 (13 unique candidates, 39 records; ledger verified before and after):
  - 10 s: 2 attained, 11 incorrect. 15 s: 2 attained, 11 incorrect. 20 s: 2 attained, 10 incorrect, 1 unresolvable.
- Not an accuracy claim: 13 candidates, no matched baseline. Scored with the predetermined V1 definitions.

## Zero-shot forecaster evaluation on protected recordings (90212) — REPORTING ONLY, no selection
- Pre-registered in docs/ROAD90_ZEROSHOT_PREREG.md (b47b2bf; grid clarification fa8f8fb). Seed 212; 400 decisions over 77 markets.
  Raw results local: ~/.kalshi-research/zeroshot/zeroshot_eval_1797112748.json.
- Directional accuracy (YES side, non-zero moves; Wilson 95%) is 0.48 to 0.56 across all models and horizons. Most intervals include 0.5.
  Exceptions that exclude 0.5: Chronos-2 at 10 s (0.557, 0.506 to 0.607) and 120 s (0.565, 0.516 to 0.613). These are 30 cells
  without multiplicity correction and are reported, not claimed.
- Every model's MAE is higher than the persistence baseline (mid held flat) at every horizon, e.g. 120 s: TimesFM 13.5c,
  Chronos-2 13.0c, persistence 12.3c.
- No model is promoted, selected, calibrated or used for Telegram. The protected results are not used to tune anything.

## R90-235 restart recovery test (90212) — PARTIAL
- Three sequential 60-second worker restarts: run 1 emitted 0 ticks (started about 30 s after a recorder rotation into a new
  .partial file); runs 2 and 3 emitted 13,387 and 13,346 ticks with data lag p50 about 1.25 s. Cause of run 1 is NOT identified.
  Recovery is therefore NOT verified; the first-start-after-rotation case needs investigation.
- End-to-end market-event-to-Telegram latency: NOT measured (the gate is closed, so no predictive message is sent).

## R90-235 zero-tick startup — diagnostics (90213), root cause NOT yet confirmed
- Startup builds books from the previous complete file only (emitting nothing). In the simulated startup, that file
  left 1 of 5 markets with a valid top; the new partial file's deltas for the active market applied cleanly
  (54,629 of 54,629 seq_status ok), so delta handling is not the cause.
- The new .partial file has no snapshot for its first ~487k records; its first reconnect appears about 527 s after file start.
  A market with deltas but no valid book cannot emit (fail closed), so a short run right after rotation can legitimately emit 0.
- Not yet proven that this explains run 1; the fix is to log startup book state (valid tops, markets with deltas but no
  valid book, first emit time) so the next zero-tick start is diagnosable. Restart recovery remains NOT verified.

## R90-235 zero-tick startup — explained as time-to-first-valid-book (90213)
- Startup diagnostics now logged (startup record: seed file, markets in books, valid tops; first_emit record: seconds since start).
- Run with 30 s: 0 ticks. Run with 60 s: startup 1 valid top of 5 markets; first emit at 44.3 s; 16,377 ticks.
- So the zero-tick runs were windows that ended before any market had a valid book. This is fail-closed warm-up
  (no emit without a valid book), not a delivery fault. Not yet a fix: time to first valid book is 44 s here and is
  the remaining latency to reduce. Restart recovery is still NOT verified across the full set of restarts.

## Exchange-to-Kalshi repricing, first descriptive run (90218) — UNDERPOWERED, no delay detected
- Pre-registered (docs/ROAD90_REPRICING_PREREG.md, 4b849fc). Protected recordings used for descriptive reporting only.
- Overlap with venue captures: 12 Dec 23:23 UTC onward. Two markets: KXBTC15M-26DEC121830-30 (387 joint seconds, OKX;
  368 Bitstamp) and KXBTC15M-26DEC121845-45 (352 OKX; 333 Bitstamp). Binance.US had too little overlap (205 to 243 s);
  Coinbase had 0 joint seconds in one market and 355 in the other.
- Lags 1 to 120 s all tested; Bonferroni over 480 tests. No lag passed the corrected threshold for any venue.
- UNDERPOWERED: the corrected threshold is a correlation of about 0.85 at these sample sizes, so this run cannot rule out
  a real delay. Receipt-lag medians: OKX 0.78 s, Bitstamp 0.79 s, Binance.US 0.77 s, Coinbase 0.73 s.
- Kraken: no trade collector in the repo; not measured.
- Result file: ~/.kalshi-research/repricing/repricing_1797118649.json (local).

## Exchange-to-exchange lead-lag, first 21-minute run (R90-236, 90219/90220) — no lead detected at 1-second resolution
- Span 1,271 s; venues: Binance.US, Bitstamp, Kraken, OKX (Coinbase not in this analysis file).
- All 12 ordered pairs: verdict no_clear_lead. Peak correlations 0.22 to 0.40, all at lags of -2 to +2 seconds,
  mostly at lag 0. Simultaneous co-movement is strong; no venue leads another by a detectable whole-second lag.
- Sub-second leadership cannot be measured from 1-second rows and is not claimed either way.
- Result file: ~/.kalshi-research/leadlag_20min.json (local). Kraken pairs included; Kraken overlap is short.

## Venue-only predictive test, first run (90225) — Bitcoin price only, NOT Kalshi accuracy
- Pre-registered e708420. Fit on 8–12 Oct (dev); scored once on 13–14 Oct (validation). Momentum baseline = sign of the 15 s return.
- Result file: ~/.kalshi-research/venue_pred/venue_pred_1797120815.json (local).
- 5 s: candidate 0.575 vs baseline 0.561, diff +0.014, Bonferroni CI [+0.009, +0.021] → adds value on these days.
- 10 s: candidate 0.567 vs baseline 0.559, diff +0.008, Bonferroni CI [+0.001, +0.015] → adds value on these days.
- 15, 20, 30 s: no demonstrated incremental value.
- 60 s: diff −0.010, Bonferroni CI [−0.019, +0.000] → worse than baseline. 120 s: diff −0.014, CI [−0.026, −0.000] → worse.
- CAVEATS: two validation days only; no fees, spreads or execution; Bitcoin, not Kalshi; the validation days are now USED and
  cannot serve as untouched validation again. Any advantage requires a fresh untouched test (next pre-registration).

## Fresh untouched confirmation of the 5 s and 10 s Bitcoin candidate (90228) — Bitcoin only, NOT Kalshi
- Pre-registered e86d4a1. Frozen model fit on 8–12 Oct only. Scored once on 15–16 Oct (132,640 and 148,613 decisions).
- 5 s: candidate 0.582 vs momentum baseline 0.555; diff +0.027; Bonferroni CI [+0.021, +0.032] → adds value on fresh days.
- 10 s: candidate 0.568 vs baseline 0.552; diff +0.016; Bonferroni CI [+0.011, +0.021] → adds value on fresh days.
- Result file: ~/.kalshi-research/venue_fresh/venue_fresh_1797121989.json (local).
- CAVEATS: Bitcoin direction only, no fees or spreads, two fresh days, and no Kalshi link. Not a usable Kalshi
  warning. The 15 s and 20 s horizons showed no advantage and are not claimed.

## Registered October 1–7 Binance rebound study (90229 / Codex protocol) — Bitcoin only, NOT Kalshi
- Run: research_road90_venue_precursor.py (Codex package on integrate/codex-90222-225), exit 0, 1–3 Oct fit, 4–5 Oct calibration, 6–7 Oct one-pass assessment. Archives checksum-verified (7/7 CHECKSUM_OK); protocol hash 64cc6055…; manifest d2d09238…; protected windows digest 5bb8fe3b….
- Headline (price-only vs price+executed pressure, hour-weighted Brier difference, corrected interval includes zero at every horizon): no demonstrated advantage. Example 5 s: −0.00014 [−0.00057, +0.00022]; 15 s: −0.00026 [−0.00110, +0.00067]; 120 s: −0.00107 [−0.00492, +0.00271].
- Descriptive warning counts (price-only, rights/warnings): 5 s 53/107 (coverage 0.6%); 10 s 161/262 (1.5%); 15 s 333/476 (2.7%); 20 s 571/782 (4.4%); 120 s 8416/10432 (58.7%). Positive base rates: 5 s 7.4%, 10 s 13.4%, 15 s 19.2%, 20 s 24.7%.
- Interpretation: the precision above base rate at 15–20 s is descriptive only. The registered comparison is model against model, and that is null. Coverage is very small, these are one two-day window, and this is NOT a usable or executable Kalshi warning. Result file: ~/.kalshi-research/hist/precursor_90229.json (local).
