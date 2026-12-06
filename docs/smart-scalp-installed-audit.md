# Independent Smart Scalp release review

The reported Oracle release was `5db8d3b` and the fetched Claude tip was `b16d696`. This review inspected Git objects and used local fixtures. It did not connect to Oracle or Kalshi using any credential.

## Release comparison

`9f82db8` is an ancestor of `5db8d3b` through `0bd7f46`. The installed-source versions retain the displayed-size BUY gate, quote-linked expiry, pre-dispatch expiry recheck, invalidation of queued position advice, active-unit and fresh-state postflight, and SCALP2 net-per-signal reporting. Owner-facing PAPER BUY, EXIT WATCH and FINAL 5 MIN formats are concise. The opening alerts use a separate sender and their source is unchanged. The later account hardening and one-BUY-per-market experimental profile are only on the isolated review branch. A production status note is not independent evidence of an installed binary or Tailnet ACL.

The account monitor in the installed source has a GET-only allowlist for key metadata, fills, positions and settlements. Order and transfer methods and routes are excluded. The isolated branch additionally pins the authenticated origin, rejects ambiguous scopes and partial pages, binds the journal to the verified key/subaccount and defers factual notices until reconciliation. The owner-run key installer on the isolated branch stages and verifies a key before publication and preserves existing files. Its server-side stage is tested locally. Windows PowerShell 5.1 and live key compatibility remain unverified.

## Repairs and verification

- A failed outbox write used to mark a factual fill event as recorded for notification, losing its notice permanently. It now retries using the stable delivery key until enqueued or expired. Backfill can change a cycle ID and turn an earlier BUY into BUY_ADD. Notification identity now follows the exchange fill and economic leg, including deduplication against old event keys. The journal and real execution evidence are preserved.
- The local lifecycle test runs from an authenticated BUY through position reconciliation and dashboard EXIT WATCH, then a partial sale and full close. It checks weighted entry, remaining size, exact fees, realized net, retained history and one closing notice. Scope refusals, second-page 429, bid depth, date boundaries, restart, old notices and settlement conflicts have separate fixtures.
- The release verifier checks account state for credential markers before displaying status. It reports sanitized sender fields and checks both legacy and experimental quote-bound alerts for late delivery.
- Final-five metrics now distinguish a real WAIT from an invalid or unverified forecast. New records retain the market opening and quote receipt. The scorer verifies ticker/window alignment, benchmark midpoint from the recorded bid and ask, and the original decision policy. Official-label ingestion checks opening alignment and that the result was observed after close. Later outcome conflicts are excluded from scoring without rewriting the original labels. Kalshi midpoint and fair value Brier and direction comparisons use the same contracts and timestamps. Older rows without quote timing proof are shown separately.

## Published accuracy evidence

The reported 63/75 equals 84.0% directional accuracy. If the 12 reported WAIT rows are valid, coverage is 75/87, or 86.2%. The raw 87 forecast rows, their quote receipts and an independent settlement export were unavailable, so those figures and the reported Brier 0.133 remain unverified.

The archived FRONTIER1 minute-10 holdout contains 504 matched contracts. At the published 0.55 call threshold, Kalshi midpoint was 399/473 correct with 31 WAIT and Brier 0.1290. Distance/volatility was 390/468 with 36 WAIT and Brier 0.1359. The engine was 377/443 with 61 WAIT and Brier 0.1438. Brier uses the 504 matched probabilities in each comparison. The different directional coverage prevents using the standalone accuracy figures to claim incremental direction skill. These published holdout results were inspected only. No model was tuned or promoted against them.

SCALP3-PT has preregistration and a paired evaluator but no available completed 300-market prospective export. The evaluator reports after-fee net per signal and per filled trade, fill and win rates, missed exit rates, market-close drawdown, clustered intervals and predeclared regime breakdowns, with notification plus human delays when supplied. The registered comparison remains target exit versus frozen S1 on identical entries. A new time-only or adaptive comparator would be exploratory. The archived 264-market adaptive study remained negative after fees for both the fixed bracket and adaptive exits (−3.81¢ and −3.77¢ per trade); the paired difference interval of −0.087¢ to +0.166¢ spans zero. Quote touches are not counted as filled profit.

## Handoff

Merge the isolated commit after review and CI. Verify the exact installed SHA and owner-only access to the scalp route and account JSON before enabling credentials. Keep the account state at NOT_CONFIGURED until the staged read-only key check and live reconciliation are verified. The earlier opening model and alert schedule require no migration. Do not enable the experimental Telegram profile as part of this audit.

For a read-only independent final-five audit, export a separate official settlement mirror with `outcomes7(ticker,opens_at,outcome,seen_at)` and any `official_outcome_conflicts`, then run:

```text
python scripts/audit_scalp_final5.py --ledger <scalp-ledger> --official <official-settlement-export> --as-of <ISO-timestamp-with-offset>
```

For SCALP3-PT, use the first registered 300 qualifying markets and freeze the matched entry IDs and source quote/settlement evidence before running the evaluator. Keep protected data untouched. No deployment, account activation, Telegram delivery or execution was performed during this review.
