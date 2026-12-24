# ROAD 94 — COMMAND 90310 parallel execution findings (2026-12-24, UTC)

Research only. No trading, no production change, no fee value invented. Counts below were read from production with
read-only queries (sqlite `mode=ro`) and recomputed locally. Official outcomes are from the public Kalshi market
endpoint (`result`, `status`), not from production tables.

## Priority 1 — MINUTE-6 FINAL

**Answer: MINUTE-6 FINAL is not reaching Telegram, and this is by owner policy, not a fault.**

- `telegram_policy.py` (owner policy 2026-12-02, live copy in `/home/opc/dual-ai-alerts`) lists "minute-6 four-line
  updates" as legacy. The only authorised prediction kinds are FIRST 6 MIN, FINAL 5 MIN, BUY SIGNAL and SELL SIGNAL.
- `minute6_runner.py` records each decision, then sends through the policy wrapper. The policy refuses it, and the row
  becomes `POLICY_SUPPRESSED`.
- Deliveries: 966 `SENT`, all dated 2026-11-26 to 2026-12-02. Every row since 2026-12-02 is `POLICY_SUPPRESSED`
  (2,031 rows). Last `SENT` at 2026-12-02 23:21 UTC.
- The earlier accuracy claims (93.3% / 92.5% / 92.2%) are therefore accuracy of recorded, unsent decisions.

I did not re-enable MINUTE-6 delivery. Doing so would contradict the owner policy.

### Measured accuracy (decisions with official settlement, directional UP/DOWN calls only)

| Window | Directional calls (coverage of all decisions) | Settled | MINUTE-6 hit vs official | Matched favourite baseline (market mid) | Matched BTC-vs-threshold baseline |
|---|---|---|---|---|---|
| 24 h | 12 (13.8%) | 12 | 12/12 = 100.0% | 100.0% | 100.0% |
| 72 h | 48 (17.3%) | 48 | 46/48 = 95.8% | 95.8% | 95.8% |
| 7 d | 113 (17.2%) | 113 | 104/113 = 92.0% | 92.0% | 92.0% |
| All history | 545 (18.2%) | 545 | 489/545 = 89.7% | 89.7% | 89.7% |

- Call-level check (all 545 settled directional calls): every call agrees with the market favourite at decision time
  (mid of Kalshi UP bid/ask above 0.5), and with the BTC-vs-threshold sign. MINUTE-6 is restating the favoured side.
- The stored outcome column agrees with the official settlement on all 545 calls (0 conflicts).
- Market favourite was right on 489 of 545 (89.7%). Settled UP base rate 48.8% for all history.
- Calibration (consensus confidence bins, all 545 settled calls): 0.7–0.8: 81.9% (n=105); 0.8–0.9: 88.7% (n=326);
  0.9–1.0: 100.0% (n=114). These bins are high because the markets were already priced at the same side.
- Timing: lock 5.0–53.6 s after cutoff, all 3,002 locked before close. No lookahead found in the timestamps.
- Coverage: 545 of 3,002 decisions (18.2%) were directional; the rest were WAIT.
- Official settlement: all 3,002 MINUTE-6 tickers finalized via the public Kalshi endpoint, read at 18:22 UTC.

Conclusion: no evidence that MINUTE-6 adds information beyond the Kalshi favourite. The 92% figure is not a validated
edge and must not be presented as one.

## Priority 3 — shadow decisions (62,989 bid-direction decisions)

Production `scalp_horizons.scoreboard` run read-only on `scalp/horizons.sqlite3` with the service's interpreter:

| Window | Horizon | Eligible | Correct | Wrong | Wait | Accuracy | Coverage |
|---|---|---|---|---|---|---|---|
| 7 d | 120 s | 33,942 | 9,167 | 8,383 | 4,860 | 52.2% | 75.1% |
| 7 d | 180 s | 31,326 | 6,643 | 5,967 | 3,064 | 52.7% | 77.2% |
| 7 d | 240 s | 28,708 | 5,268 | 4,811 | 2,568 | 52.3% | 76.4% |
| 7 d | 300 s | 26,104 | 4,892 | 4,347 | 2,627 | 52.9% | 74.7% |
| All | 120 s | 111,120 | 36,820 | 32,397 | 13,589 | 53.2% | 80.1% |
| All | 240 s | 94,026 | 26,633 | 22,769 | 10,238 | 53.9% | 79.3% |

The 24 h and 72 h windows are in `/tmp/score_shadow.json` on the host. No horizon shows a clear edge over a coin flip.
Shadow accuracy is not a validated predictive result.

## Priority 3 — FIRST 6 MIN returns WAIT

- Model `first6-logit-v0-20261122` (`vendor/src/signals_display/first6.py`). Its own docstring says the out-of-sample
  result was 69/128 = 53.9%, Brier 0.2485 equal to the base rate, "no measurable skill".
- Output p_up for all 3,002 openings lies between 0.4497 and 0.4561. The intercept is -0.188 and the feature weights
  are 0.001–0.003, so the prediction is essentially constant. The WAIT band is 0.45–0.55 with threshold 0.55.
- So WAIT is the correct output of a model with no skill. It is not a plumbing bug. Lowering the threshold would
  manufacture calls, which the owner ruled out.
- Next step for real improvement: retrain only on eligible, unprotected data (see priority 2), then score prospectively.

## Priority 3 — dual-AI categories (sent.sqlite3, read-only)

Previously reported numbers stand, with the column-mapping caveat in the earlier summary. Matched baselines for AI #1,
AI #2 and COMBINED have not been computed in this pass. MASTER AI, Engines A–K, FINAL 1 MIN, BUY, SELL and FLIP
were not scored in this pass.

## Priority 4 — dynamic target defect

Reproduced on production (`scalp.sqlite3`, table `events`, kind `TARGET_PREDICTION_OUTCOME`, execution version
`causal-quotes-v2`):

- Last 7 days: 4,012 labelled outcomes, all 4,012 with identical flags across 30/60/120/240 s.
- All history: 70,624 labelled, 61,664 identical (87.3%), 8,960 differ (horizons expire at different times).
- Writer: `scripts/smart_scalp_service.py`, `EXECUTION_VERSION = "causal-quotes-v2"`, file modified 2026-12-07 00:35 UTC
  on the host.

**Root cause (code, `tp_exit_step`):** one `net` value per quote is shared by all horizons. The first crossing sets one
arrival time. Every pending horizon then resolves from the same post-arrival quote. Horizons differ only when one
expires first.

**Correction (isolated, separate version):** `scripts/research_road90_target_relabel_90310.py`, label version
`horizon-confirm-v3`. Each horizon is evaluated on its own deadline: crossing, then confirmation after latency, stop
before confirmation sets False, no observed quote is None. Tests:
`tests/test_research_road90_target_relabel_90310.py` (8 synthetic cases, all pass). Original outcome rows are not
rewritten. The net function must be supplied from verified fee evidence; none is verified.

Not done: applying the corrected labeller to the production ledger, and PR #51's horizon-hit audit on the corrected
ledger. Both need the fee decision first.

## Priority 5 — worker restart safety and rollover

**Crash loop found and partly fixed.** Between 17:55 and 18:13 UTC the V0 monitor and feature recorder were relaunched
repeatedly. The supervisor logged "3 relaunches within 900 s; not relaunching in a loop" and blocked both workers. The
feature recorder was also stopped as stale twice (heartbeat ages 539 s and 722 s).

- Worker stdout and stderr were sent to `DEVNULL`, so the cause left no trace.
- Probes: the V0 monitor survived 170 s and 45 s runs with default arguments. The feature recorder survived a 150 s
  run, but once exited with code 1 and no output. The root cause of the silent exits is not yet identified.
- Change made: `scripts/research_road90_flip_supervisor.py` now appends worker output to
  `~/.kalshi-research/logs/<worker>_supervised.out|.err`. Test: `tests/test_road90_supervisor_logs_90310.py`. The 90286
  supervisor tests still pass (10 total).
- Supervisor restarted (only my two processes, 19556 and 28452, were stopped). The new one was started by
  `scripts/road90_start_flip_supervisor.ps1`, which tested the start path. The workers were not restarted by hand;
  the new supervisor adopted them (`blocked: []` at 18:17:53 UTC).

**Rollover.** The V0 monitor ledger (`flip_v0.jsonl`) and the specialist outcome ledger have rows for consecutive
markets (suffixes DEC241245, DEC241300, DEC241315, DEC241330). Both ledgers were written at 18:17:59 UTC. This is
evidence of rollover across at least three consecutive closes, not of settled outcomes for all of them.

**Unresolved:** the cause of the silent worker exits. Next step is to read `logs/*_supervised.err` after the next
exit. The starter's Startup launcher is in place. A reboot test was not run (owner forbids restarting Windows).

**Later finding (18:19–18:25 UTC):** the feature recorder stopped writing heartbeats at 18:19:14 with
2,562,230 records processed and rss 74.8 MB. The supervisor stopped it as stale (heartbeat age 345.8 s) and relaunched it
at 18:25:00. The new error log is still empty, so this is a silent hang, not a crash. The likely cause is that one
`mon.step()` call processes the whole backlog before returning, so the heartbeat stops during the catch-up. The
catch-up volume is visible in the counts (302,069 records, then 2.27 M within a minute). This is the bounded-processing
problem the owner flagged. The fix (cap records per step and checkpoint between steps) is in the recorder in
`wt-road90-pr49`, not yet implemented.

**Telegram:** FINAL 5 MIN is delivering (88 `SENT` in the last 24 h, latest 8 minutes before the check). No other
category was restored, and no test message was sent in this pass.

## Priority 2 — training packet components (not requiring the fee document)

- `~/.kalshi-research/training_eligible.json` lists 64 files at 2026-12-24 17:55 UTC (the earlier note said 61; the
  marker has grown). All 64 exist.
- Protected-span check: no eligible file starts before the 2026-12-17 18:00 UTC boundary. The one file starting
  nearest the boundary, `ws_1797532356`, begins 1,956 s after it. The file just before it, `ws_1797528756`, overlaps
  the boundary and is not in the list.
- Market count: 231 unique KXBTC15M markets appear in the 64 files (per-file 1–5). Official settlement via the public
  Kalshi endpoint: all 231 finalized (114 YES, 117 NO), read 18:23 UTC. Those are the markets that have settlement
  evidence for the packet. Still missing for the packet: verified fee documents, receipt and exchange clock
  verification per market, depth fields and immutable digests. The count is in `market_count_90310.json` in the scratchpad
  (not committed).
- Fee evidence: none. The FLIP outcome ledger's `fee_status` field reads `unverified_official_schedule_not_retrieved`.
  The official PDF needs a manual download (owner action). PR #51's exporter stays blocked until then.

## Not done in this pass

- PR #51 packet build and PR #50 fits: blocked on the fee document.
- Four specialist fits, the separate executable appreciation study, and freezing before prospective testing.
- Bounded loader integration and the memory fix: the Road90TrainingRun 20-minute limit is still a stopgap.
- Scoring BUY, SELL, FLIP, FINAL 1 MIN, MASTER AI and Engines A–K.
- Applying the corrected labeller to the production ledger.

## Follow-up: stall fix and PR #52 / #53 verification (commands 90313–90317)

- **Stall root cause and fix:** `Monitor.step` drained a rotated recording in one call (`_drain_old`, unbounded loop).
  Heartbeats stopped while the backlog was drained, so the supervisor marked the recorder stale. Rotated files are now
  queued in `old_tails` and drained in `MAX_BYTES_PER_STEP` chunks; each step returns with heartbeats and pruning intact.
  Test: `tests/test_road90_monitor_rotation_90310.py`. Existing monitor tests (9) and recorder tests (9, against the
  changed monitor through `ROAD90_MAIN_SCRIPTS`) pass.
- **Workers restarted** (only the two supervised worker processes stopped; the supervisor relaunched them at 18:31:04
  with the fixed code). Both heartbeat; supervised error logs are empty. The feature recorder hit the supervisor's
  3-relaunches-in-900-s limit during this restart. It was relaunched and is running.
- **PR #52** (`codex/road94-90314-flip-verification`, 9a58eeb), isolated worktree `wt-pr52-90314`:
  `test_research_road94_flip_qualification`, `_horizon_hit_audit`, `_flip_specialist`, `_flip_history`: 17 passed.
- **PR #53** (`codex/road94-90316-flip-thresholds`, 82cfd50), isolated worktree `wt-pr53-90316`: the same qualification
  and horizon-audit tests: 20 passed. Both use synthetic tests only.
- Running the whole test suite in these worktrees fails at collection on Windows (`fcntl` is Unix-only in
  `test_watchdog_8768.py` and related modules). That is a platform limit, not a regression. Tests run with
  `PYTHONPATH=scripts;.`.
- **Fee evidence folder** `C:\Users\dj_he\.kalshi-research\fee_evidence_90309\` is empty. No fee document has been
  supplied, so fee-aware validation and PR #51's exporter remain blocked.
- **Not done:** training the four specialists on the 231-market packet (blocked on fee evidence and on PR #46
  descriptor assembly); the PR #50 pipeline on those markets; any qualified FLIP Telegram delivery (no model has passed
  its registered gates on verified data); scoring of MASTER AI, Engines A–K and FINAL 1 MIN.

## Command 90317 — fee-independent base rates (gross, unvalidated)

Source: `flip_specialist_outcomes_v2.jsonl` (recorder output, `fee_status` unverified). Rows with decision time on or
after 2026-12-22 00:00 UTC only. That excludes the 90301 study windows (Dec 17–21) and the protected span. Gross appreciation
is the modelled bid move against the entry ask, before fees. These are unconditional base rates of all specialist
decision rows, not model predictions. The threshold of +5 cents is descriptive only, not a target.

- Distinct markets in this window: about 36–40 per band, so roughly 40 markets in total. The sample is small.
- Share of decision rows with gross appreciation of at least +5c, at 10 s / 30 s / 60 s:
  0.1–1%: 0.1% / 0.0% / 0.1% (n≈1.8k / 1.4k / 0.9k rows, 26–32 / 21 / 14 markets);
  1–3%: 1.2% / 1.6% / 2.1%; 3–5%: 1.5% / 5.3% / 6.7%; 5–10%: 3.7% / 7.9% / 11.5%;
  10–20%: 8.7% / 17.9% / 24.2%; 20–100%: 10.1% / 19.9% / 28.0%.
- Rows overlap heavily within each market. These rates are not independent-market precision.
- No model was fitted or qualified on these numbers. The V0 rule's 74–84% figures measure a same-contract ask fade, not
  executable appreciation, and are not reported as FLIP precision.

Not done in this pass: the durable resumable checkpoint for the feature recorder (its catch-up queue is in memory, so a
restart falls back to the newest file); the PR #51 packet with verified fees; PR #50/#53 fits; any Telegram qualification.
