# Five-line accuracy integration

This branch starts at the active opening integration head `9acba92b658197c66945a347e0084d6bca317f0b`. Claude had already cherry-picked the prior report, capture, shadow-liquidity and documentation fixes as `7312523`, `e5b0d81`, `8bf8f06` and `a14debf`. Review the new audit against that active lineage. Claude's subsequent `3c6121c` permits AI #1 inputs received after its reference-price receipt and by opening. It also adds a separately labelled receipt-timed Kalshi benchmark while preserving the original exchange-event proof tier.

## Private export contract

Provide a consistent read-only copy of the alert ledger containing `openings`, `outcomes7`, `official_outcome_conflicts`, `first6`, `first6_outcomes` and `minute6`. Include `opening_models` where available. Provide the original `/api/minute6` JSON snapshot with its top-level `generated_at` and `scoreboard7.window`. Use the same snapshot cutoff for the ledger. Delayed archival copies may contain conflicts discovered after the dashboard snapshot.

Provide a separately authenticated Kalshi official settlement JSONL export. Every row has `ticker`, `opens_at`, `closes_at`, `observed_at` and official `outcome` (`UP` or `DOWN`). Supply its SHA-256 through the trusted private handoff. The hash checks the identity of the supplied bytes. Authenticating the original official export is part of that handoff. Duplicate markets, invalid times and checksum mismatches fail the import. Ledger conflicts and mismatches are excluded and reported. FIRST 6 MIN uses the two immutable BTC reference prices, so its directional count has a different denominator. Independently checking those prices still requires their original Coinbase receipts.

```sh
python scripts/audit_five_accuracy.py \
  --ledger /private/sent.sqlite3 \
  --official-jsonl /private/official-settlements.jsonl \
  --official-sha256 VERIFIED_OFFICIAL_SHA256 \
  --dashboard-json /private/minute6-snapshot.json \
  --start WINDOW_START_WITH_OFFSET --end WINDOW_END_WITH_OFFSET \
  > /private/five-line-accuracy-audit.json
```

When a dashboard snapshot is supplied, its `generated_at` is the default evidence cutoff. Use `--as-of` to supply an explicit cutoff. Comparisons report a window or timestamp mismatch before comparing counts. Settlements seen later than the cutoff do not enter the recount. Without an independent export, the result is labelled `LEDGER_ONLY`.

## Dashboard data contract

The audit builds `five-line-accuracy-audit-v1` with ordered `models` keys matching the five existing predictions. Each row provides correct, wrong, WAIT, missing, eligible, accuracy, coverage and probability sample size. `last_updated` is report generation time. `evidence_as_of` names the ledger cutoff. Null accuracy means no directional calls. Null Brier or log loss means there was no valid recorded probability sample. Calibration bins are observed reliability, including for the uncalibrated combined average. Missing probability or identity is explicit. AI #1 identity comes from recorded ledger metadata, and FIRST 6 MIN uses its stored version. Other versions remain unknown when the source does not record them.

Use the aggregate artifact as a **separate audit view** alongside `scoreboard7`. Preserve the scoreboard's existing window, official counts and visible history. A comparison measures the archived dashboard against the audit's exact scope and timestamp. It can identify a discrepancy without deciding which records to change. Keep unknown model IDs visible as unknown. The original `/api/minute6` data and alert cadence remain the runtime interfaces.

The alert ledger's generation and claim clocks can show recorded delay. They do not establish original inference and input receipt for legacy calls. Keep verified at-open shadow evidence, before-settlement locks and retrospective study results separate using the [strict evidence report](opening-evidence-validation.md). Do not link research wins to live scoreboard rows.

A synthetic check on the active base reproduced a remaining threshold difference: `dual_ai_alerts.direction(0.45)` returns WAIT, while the repaired shadow scorer counts a DOWN. The notifier subtracts 0.55 from 1 in binary floating point. The audit preserves the originally recorded call even at this boundary. A notifier change would affect future messages and requires Claude's separate review. Historical calls must not be reclassified.

A separate shadow-lock repair loads the hash-verified CAND2 artifact once per watch invocation. The prior watch called the loader on every poll, including polls without a due market. A bounded synthetic watch reproduced six loads in one invocation. The regression test checks one load across three polls. Direct one-shot locks still load their own pinned artifact. The watch's time budget, scoring rules and stored predictions keep their existing semantics.

## Review order

1. Keep the prior scoring, capture and liquidity commits already integrated upstream. Use the [evidence handoff](opening-evidence-validation.md) for context and Claude's integration notes for the follow-up corrections. Preserve the registered FX2 cohort and its documented pre-start amendment.
2. Review the new audit commit and run it privately against the identical ledger and scoreboard timestamp. Account for every excluded settlement, invalid record and missing probability before interpreting a difference.
3. Have Claude wire the aggregate artifact to the existing dashboard's audit view only after validating the real data and its dependency versions. To roll back the report, restore the previous review script or remove the separate audit view. Historical scoreboards and prediction ledgers require no migration.

The active repository documents XM0 as a retrospective test. Its full cross-asset model had worse Brier score than BTC-only on 244 assessment markets. The historical candles establish interval-close times. They do not prove that the closing candle had reached the model when the market opened. Preserve XM1 and all other registered cohorts. For a disjoint repeat, use verified timestamped observations for BTC and any candidate reference assets, compare incremental impact on matched markets, and preserve the independent 180-second sequence, AI #2 and consensus evaluation.
