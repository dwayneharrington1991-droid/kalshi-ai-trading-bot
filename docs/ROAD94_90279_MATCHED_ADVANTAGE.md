# Road to 94 command 90279

## What was measured

Claude's read-only MINUTE-6 audit reported 415 correct of 465 for both
the AI and the Kalshi favored side, with zero directional disagreements.
Its probability comparison used the UP ask and reported Brier of
0.0922 for the AI component and 0.0905 for the ask. The result is
descriptive. It does not identify whether either source had advance
information, and the ask should not be treated as a bid/ask midpoint
in later comparisons. The follow-up identified BTC-based known
components and an unverified learned-engine input. None of those
production outcomes was opened or used here.
[Published read-only audit](https://github.com/dwayneharrington1991-droid/kalshi-ai-trading-bot/blob/607cbe2/docs/ROAD94_90276_AI_VS_KALSHI.md)

The new development experiment used receipt-clock Polymarket book
features and completed Bitstamp BTC/USD minute bars. It is a new matched
cross-source ablation on the first four development markets of the
previously pinned August 19 four-hour book sample. The first two fit
the models, and the next two form a chronological development check.
The two previously assessed markets from PR #45 did not enter feature
construction, fit or scoring. Bitstamp has no actual local receipt
clock in this archive. The comparison therefore models five seconds of
publication and transport delay, and a second control uses 65 seconds.
It cannot measure actual cross-exchange lead.

All forecasts share the same displayed bid anchor and the same eligible
observations. Persistence uses the bid directly. The spot-only model
adjusts the anchor using past BTC returns and spot volatility. The
combined model also uses the spread, book state and sequential quote
changes. Peak and terminal bids are distinct labels. Missing paths are
reported and left unresolved. These are price forecast errors in
percentage points, without a fill or fee inference.

| Horizon and target | Matched rows / markets | Persistence | Quote only | Spot-only adjustment | Quote + spot | Quote + older spot |
|---|---:|---:|---:|---:|---:|---:|
| 30 s peak | 256 / 2 | 0.94 | 1.11 | 1.37 | 1.27 | 1.25 |
| 30 s terminal | 256 / 2 | 1.36 | 1.53 | 1.42 | 1.65 | 1.58 |
| 120 s peak | 80 / 2 | 2.11 | 2.34 | 3.81 | 2.74 | 2.39 |
| 120 s terminal | 80 / 2 | 3.16 | 3.68 | 2.69 | 4.07 | 3.80 |
| 300 s peak | 26 / 1 | 2.12 | 5.48 | 6.72 | 5.68 | 5.71 |
| 300 s terminal | 26 / 1 | 3.35 | 10.50 | 2.27 | 12.10 | 12.40 |

The combined model did not beat the matched quote model at any tested
horizon and target. The older-spot control performed better than the
five-second-delay model at 30 and 120 seconds. The isolated spot-only
terminal improvement came from a tiny development sample and did not
transfer to the combined model or peak targets. At 120 seconds, 356 of
436 eligible rows were unresolved, and the 80 rows with complete paths
represent two four-hour contracts. No reliable leading advantage,
Kalshi opportunity precision, or economic edge follows from this test.
[Aggregate replay](results/road94_90279_cross_source_value.json)

## Matched official settlement evaluation

Use the new read-only scorer on a separately registered and matured
KXBTC15M phase. The comparator roster can include production, a BTC-only
model, a Kalshi-only model, a combined model and MASTER. The scorer
uses the Kalshi midpoint and favored side, the verified spot-versus-strike
direction, and an independent reference volatility/averaging scenario.
It reports exact matched calls, ties, disagreements, Brier and log loss,
pairwise directional counts, missing predictions and complete-roster
coverage. It also compares the combined model directly with each
constituent when present. Qualification requires independent review.
Paired UTC-day intervals are reported only with at least 15 days and
100 matched markets and are adjusted across the registered comparisons.
Day clustering is an uncertainty diagnostic and does not prove stationarity.

Use the immutable production lock as the clock. Include offset 365
if the records were actually locked five seconds after minute six.
A 360-second lock is a separate stage. Forecast input cutoff,
emission and availability must all be at or before the decision.
The official result must have a recorded receipt after market close,
and must reconcile with the exact rule and expiration value.
Forecasts of opening-to-minute-six BTC movement must retain their
separate outcome target. This scorer accepts 15-minute settlement
targets exclusively.

Optionally attach the separate PR #41 receipt-clock quote archive and
market evidence to assess one-contract hold-to-settlement costs.
The scorer uses the verified matched decision quote, first displayed
ask available after a 3/5/10/15-second manual delay, official fee multiplier
and a preregistered per-fill slippage assumption. Missing prices remain
unpriced. P&L reports include exact jointly priced denominators. These
are holding-to-settlement simulations. They do not establish after-fee
returns for the high-upside scalp strategy.

## PR #46 handoff review

Keep the PR #46 freeze and intake protocol byte-for-byte. The matched
settlement packet is a separate target and cannot be substituted into
the selective appreciation runner. PR #46 requires the registry digest,
its `road94_selective` protocol digest, all mature phase quote and
evidence pairs, plus an externally witnessed pre-opening freeze digest.
Clock and outcome checks must occur before opening the final assessment.
The 5-second calibrated cut drives the primary selection. Replays at
3, 10 and 15 seconds are sensitivity checks of those frozen scores.
Treat the positively priced P&L subset as a subset. Report missing
attempts and pricing coverage alongside it. The minimum market count
and precision bound do not independently establish profitable execution
or statistical independence.

The separate settlement scorer accepts the existing
`road90-official-settlement/1` packet plus the per-model fields
`input_cutoff` and `available_at` along with `emitted_at`, all absolute
UTC epoch seconds. The registry adds `road94_matched_advantage` with keys
`protocol_sha256`, `comparators` (names to artifact SHA-256),
`last_sample_offset_s` (0 or 1 from official documented sampling),
`slippage_fraction_per_fill` and `stage_offsets_s` (actual seconds after
opening). Supported names are `btc_only`, `kalshi_only`, `btc_kalshi`,
`master` and `production`. Retain the December 17 18:00 UTC boundary
and all exclusions. The packet must be authorized and pinned
independently before use. No verified private packet was present here.

```bash
export PYTHONPATH="$PWD:$PWD/scripts"
export SLEDGEHAMMER_OFFBOX_WORKER=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -c 'from research_road94_matched_advantage import protocol_sha256; print(protocol_sha256())'
python -m research_road94_matched_advantage --registry "$REGISTRY" \
  --registry-sha256 "$REGISTRY_SHA" --packet "$OFFICIAL_PACKET" \
  --packet-sha256 "$OFFICIAL_MANIFEST_SHA" --out "$NEW_REPORT"
```

For the settlement cost simulation add `--quotes "$QUOTE_DIR"`,
`--quotes-sha256 "$QUOTE_MANIFEST_SHA"`, `--evidence "$EVIDENCE_JSON"`
and `--evidence-sha256 "$EVIDENCE_SHA"`. Each manifest and evidence file
must pass the existing quote intake. For dynamic appreciation, retain
the separate PR #46 runner and price-target definitions. No live model,
protected protocol, order path or notification behavior changed.
[PR #46 runner and packet requirements](ROAD94_90277_SELECTIVE_OPPORTUNITIES.md#kalshi-local-runner-with-distinct-freeze-and-assessment-phases)

## Public replay reproduction

Use the pinned book and Bitstamp data described in the prior reports.
Both archives are checked by SHA-256. Use a new output path.

```bash
python -m research_road94_cross_source_value --book "$PUBLIC_BOOK_DIR" \
  --bitstamp "$BITSTAMP_CSV" --out "$NEW_PUBLIC_REPORT"
```

Report SHA-256
`e082964f4bfd956b911a71e09d0ed1f4c462539e5bce23f47544f7b461eb0beb`.
[Book source and data terms](ROAD94_90274_REVERSAL_DIAGNOSTICS.md#new-receipt-clock-contract-experiment)
[Bitstamp provenance](ROAD90_90240_TOURNAMENT.md)
