# MASTER v1 registration — status and draft (2026-12-06 04:45Z)

**Status: NOT REGISTERED (blocked on exact inputs; nothing fabricated).** r3 does not register MASTER v1.

## Why it cannot be registered as-is
Codex's contract (`research_master_v1.py`, `research_master_v1_frozen.py`, `research_master_executable_labels.py`)
needs, per decision row: the decision quote with displayed sizes and an exchange event time, and for every engine an exact
version identity and receipt time. The live recorder (`scalp_master.py`, 8770 `e5e429f`) writes only scores. Kalshi's
REST order book (8770's quote source) has no exchange event time, so 8770 quotes can never satisfy `quote_event_at`.
The decision quote must therefore come from the registered quote bundle (8768 journal `market.observed_at` + receipt),
which is also what makes the feature ask equal the label replay's `entry_limit` (required by the join).

## What is done
- Recorder provenance `81635c5` (additive): `versions` per row, per-engine `engine_received_at`, `quote_received_at`,
  `bid_size`/`ask_size`. Scheduled guarded install: `sledgehammer-8770-prov.timer`, 2026-12-07 00:20Z (after the MASTER v0
  sealed window, before the r3 fit window), CI-gated, position-gated, auto-rollback, Telegram result.
- Exact identities that build writes (computed from the 81635c5 blobs):
  - tox `xex-tox:02df9a18552e58034861bd98f2f6b1a927bc04f41f16fc872ddb1e5e330630fd`
  - chart2 `xex-chart2:22f6b5a2ad74986f5f093402a5fe9da7c653df255bf9e9f3c203df82a7a88038`
  - mom `mom:1a1a20a5e8545b98312b57156b6a73849a7cf8de8673cd12df16f71d0924cc35`
  - flow `flow:2cef208b8c7ff136b77f5d5843e47c0b2be6d2d48c9d0b658813bf45d05bdc4b`
  (any later 8770 install changes mom/flow identities -> those rows become engine-unavailable, never mislabelled)

## Remaining before a MASTER v1 registry can be frozen (owner: Codex + Claude)
1. A feature-packet exporter (`master-v1-features.v1`) joining, at the label replay's exact decision times (slots 90/450 s),
   the registered quote-bundle decision quote with the latest recorder row whose engine receipt is within 30 s. Commit it.
2. A registry with that code commit, `master_v1.versions_by_head` = the identities above (heads: executable 120 s heads
   only; settlement/BTC heads need official/timestamped label sources not yet exported), `frozen_protocol_sha256`,
   `master_executable_label_protocol_sha256`, `executable_delay_seconds` = 5, full protected inventory.
3. To use the r3 calendar, freeze that registry **before 2026-12-08T00:00Z**; otherwise register the next cohort
   (after 2026-12-14) instead. Do not register after fit data exists.
