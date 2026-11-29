# Opening evidence validation

This branch starts from Claude's `0bd2c23fa780faa5397538d63130d05bcb8e457c`, which incorporates the previous Codex opening sequence, order-flow exporter, and shadow metadata test. Claude's `5f55dd7` already rejects NaN and adds the Kalshi benchmark. The changes here address the gaps that remained after that integration.

| Finding | Scope of repair |
| --- | --- |
| A pre-opening lock, wrong close, or a receipt after its claimed cutoff could pass the opening classifier | Validate the timestamps that are present, join the lock's exact opening and close to the official cache, and report exact-opening proof separately from LOCK2's registered 30-second class. Historical records lacking original inference and receipt evidence do not enter the exact-opening count. Keep the existing 30-second research window and frozen specs. |
| A quote with a valid observation time could still have a stale exchange event, invalid book or later journal record | Require original exchange, collection and persistence clocks and valid YES bid/ask on the same contract. Score market mid and candidate on the same eligible rows. Missing provenance reduces benchmark coverage. This is a probability benchmark. |
| Extremely large JSON integers or malformed per-candidate containers could crash the report. An exact 0.45 DOWN could be missed through floating-point subtraction | Safely reject and count invalid values, keep missing separate, and apply the .55/.45 rule without changing the decision threshold. Include paired log loss, Brier and calibration on validated probabilities. |
| The first 180-second grid timestamp could never be filled from the v1 collector's exclusive lower receipt bound | Archive a two-second warmup for new v2 records and reject receipts at or after the opening. The evaluator still uses exactly 180 causal samples with its existing freshness bound. A fixture completes the entire path using the original exchange timestamps. Keep old archives intact. |
| Empty, negative, nonfinite and future-dated depths could appear as v2 shadow withdrawal | Reject invalid shadow depth and late receipts. Reproduce the original tiny top-of-book denominator in a fixture for all four windows, and verify the constant, comparable Kraken depth is neutral. FX1 and FX2 are separate registered tests. |

Model benchmarks in the sequence evaluator now require inference and publication evidence in addition to input times. The protected inventory adds LOCK2. The new capture window adds only warmup observations to the private archive. Predictions at each sample still have their own receipt cutoff. No selector, model weight, threshold, preregistered specification or alert pipeline was edited.

## Independent comparison of the five displayed rates

Supply the exact scoring-window start and end, a consistent read-only export of `sent.sqlite3` including conflict records, and an authenticated Kalshi official-settlement export keyed by market and opening time. Compare ticker-level outcomes against the immutable official cache before accepting differences as model errors. For FIRST 6 MIN, provide the original Coinbase opening and six-minute reference prices plus their receipt evidence. That line measures a BTC move and has a different denominator from the settlement lines.

```sh
python scripts/audit_five_accuracy.py --ledger /private/sent.sqlite3 \
  --start WINDOW_START_WITH_OFFSET --end WINDOW_END_WITH_OFFSET
python scripts/shadow_lock_report.py --alerts /private/sent.sqlite3 \
  --journal /private/quote_and_opening_journal.db --locks /private/shadow_locks.jsonl \
  --start WINDOW_START_WITH_OFFSET --end WINDOW_END_WITH_OFFSET --stdout
```

The first command independently counts stored directional calls, WAIT, and missing predictions. It excludes conflicting official outcomes and checks window clocks, market joins and recorded FIRST 6 MIN reference moves. Its timestamp counts describe historical records. They do not prove all model input receipts. MINUTE-6 FINAL's learned-input cutoff still requires original engine receipt evidence from the audit archive. The second command reports candidate-level counts and the matched midpoint benchmark. Use `proven_at_open` for the strict exact-opening result. A lock published after opening can contribute to its separate research class. Window totals describe the verified **settled** opportunities, not all listed contracts.

## Integration and remaining experiment

Claude can review the report and audit independently of the v2 capture and shadow liquidity changes. Run the commands against private consistent snapshots before scheduling a derived report. Restore a prior pinned report script to roll it back, and regenerate the report using the unchanged ledgers. Restore the prior pinned capture script to roll back new collection and retain both archive schemas. Keep the shadow-liquidity guard out of the active FX2 feature producer if the cohort has started. Evaluate it in a separate, versioned cohort so the feature definition cannot change mid-study. Never backfill a pre-opening event from later receipts. Keep all exports and verified checksums private.

Use the existing [opening-sequence protocol](opening-sequence-research.md) on a new eligible cohort. Supply private raw BTC windows, official settlements, complete protected market and opening inventories including LOCK2 and every later study, and checksums. Claude's later `bc828fa` adds the cross-market collector and XM1 in disjoint files. Include XM1 in the supplied protected inventories. For AI #2 and COMBINED CALL, compare the recorded model outputs, causal filters, momentum, nearest trajectories and fixed consensus on identical eligible markets. Reversal risk needs an independently registered intramarket crossing outcome with original post-open reference observations. A final settlement cannot establish whether a crossing happened before the close.

No raw Oracle archive or official settlement export was available in this workspace. Fixture results do not establish live percentages or predictive gains.
