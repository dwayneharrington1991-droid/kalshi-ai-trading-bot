# Road to 94 command 90274

## Why the previous warning failed

The diagnostic reproduced the frozen PR #44 120-second price-only warning
at its original 50% cutoff. It used the previously viewed assessment for
attribution, without refitting the protocol or selecting new parameters.

| Outcome at five seconds of manual reaction | Warnings |
|---|---:|
| Path unresolved before target or stop | 148 |
| Observed target missed | 20 |
| Target reached with insufficient advance lead | 10 |
| Target reached with at least ten seconds of usable lead | 1 |
| Total | 179 |

Missing spot observations explain 82.7% of warnings, and unusable lead
eliminated 10 of 11 observed target hits. A quiet one-second volume bucket
cannot prove the path stayed behind a barrier. The raw target-hit Brier
score was 0.210336 versus 0.210561 for fit prevalence on resolved rows.
Mean selected target-hit probability was 51.03%. The outcome of interest
for delivery is a different event, requiring target *and* enough lead.
The observed target rate among resolved warnings was 11 of 31. The true
target rate across the complete warning set could range from 11/179 to
159/179 under extreme assignments of missing outcomes. That range is
too broad to diagnose calibration in the missing rows. Conservative
usable precision remains 1/179 (0.56%), with 1/18 recall (5.56%).
The only detection had 19 seconds of modeled usable lead after
processing and reaction. Wire latency, fills and exchange switching
cannot be diagnosed from this spot archive.
[Frozen warning diagnostic](results/road94_90274_warning_diagnostics.json)

## New receipt-clock contract experiment

The new source is TickFoundry's public licensed Polymarket four-hour
BTC sample from August 19, 2026 UTC. It contains genuine books with
exchange and collector clocks, bid and ask ladders, quantities and
token identities. It covers six nonoverlapping active four-hour markets.
The earliest two fit upper-quantile price targets, the third fits
precursor classifiers, the fourth sets fixed thresholds, and the last
two provide a chronological assessment. The six markets span one day.
No results here qualify as independent 15-minute Kalshi validation.
The October public Kalshi files screened for this command overlap a
reserved Road to 90 window. Their hashes were verified without decoding
the files. Those observations did not enter a calculation.
[Public source and data licence](https://github.com/tickfoundry/polymarket-historical-data/tree/384b5356063697563abd549d9e46dc358dd22c71)

New feature ablations compare simple quote momentum, a quote-only
classifier, causal sequential cumulative sums of price changes, and
cumulative sums plus book-depth imbalance and replenishment. Both
sides and the full observed price range enter the book evaluation.
The models use a 45-second trailing window and stop carry-forward
after five seconds. Each operating cutoff is the prior-window score's
95th percentile. They are frozen before assessment. Actual warning
coverage can drift. Classification results measure ordinary confirmed
reversal precursors, while the high-upside experiment uses a separate
entry, price target and delay requirement.

| 120-second precursor | Correct / warnings | Unresolved | Precision | Reversal recall | Row coverage | Median usable lead on detections |
|---|---:|---:|---:|---:|---:|---:|
| Momentum | 19 / 142 | 67 | 13.38% | 25.00% | 6.35% | 38 s |
| Quote-only | 12 / 68 | 18 | 17.65% | 14.06% | 3.04% | 45 s |
| Sequential change plus depth | 53 / 426 | 219 | 12.44% | 40.63% | 19.05% | 45 s |

All three rows cover the same two assessment markets. A reversal can be
preceded by multiple warnings. Precision is counted by warning, and
recall is deduplicated by market, side and onset. Recall is conditional
on observable paths and the declared usable lead. The quote-only Brier
was 0.1963 on matched resolved rows versus 0.3545 for sequential change
and depth. The added features increased coverage and recall at this
operating cut while reducing precision. Because there are only two
assessment markets and highly overlapping windows, an independent
statistical interval would be misleading. The full result also retains
the sequential-change-only ablation and 30- and 300-second comparisons.

The high-upside path test freezes the predicted 90th-percentile peak bid
and admits moves of at least 20 percentage points and 50% relative to ask.
There is no hardcoded price target. At 120 seconds the fitted peak
forecast had 4.99 percentage points of mean absolute error, versus
7.92 for the pooled-quantile baseline and 2.05 for current-bid persistence.
It supplied 48 high-upside candidate rows across both sides. At a modeled
five-second reaction, 14 repriced at entry, 20 were unresolved, and 14
resolved on a barrier or deadline without reaching the delayed target.
Zero targets survived across all four delays at either 120 or 300 seconds.
At 30 seconds no forecast reached the high-upside admission requirement.
For the 28 observed 120-second opportunities, including missed entries,
the five-second mean was −$0.0172 gross and −$0.0272 per attempt under
an assumed $0.02 round-trip cost. Unresolved paths are counted separately.
These are cost sensitivity scenarios. They have no verified venue fee,
queue position, actual delivery, or trade fill evidence. The 300-second
breakdown and low-price strata are in the aggregate artifact.
[Book-regime metrics](results/road94_90274_book_regimes.json)

## Reproduction and remaining Kalshi data requirement

Use the off-box worker and dependencies from PR #44. For the spot
diagnostic use the already pinned 90272 archive. For the book experiment
copy the pinned TickFoundry `l2.parquet` and `reference/markets.csv`
into the same input directory as `l2.parquet` and `markets.csv`. The
experiment validates both file digests and reads only price histories,
identity and market bounds. Neither raw packet is republished.

```bash
export PYTHONPATH="$PWD:$PWD/scripts"
export SLEDGEHAMMER_OFFBOX_WORKER=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -m research_road94_warning_diagnostics --archive "$SPOT_ZIP" --out "$NEW_DIAGNOSTIC"
python -m research_road94_book_regimes --packet "$PUBLIC_BOOK_DIR" --out "$NEW_BOOK_REPORT"
```

The reports have SHA-256 values
`669ff47e868764eceb5cdca2e723e164855bdcc44b86a8c9055d08df3335c11b`
and
`51caaa8af0d81ab4e497fbd4148e20fd05684f0bfe475f7d4820fa24216f0f90`.

Claude's published recovery noted a roughly 17.5-hour recording gap
starting December 18 UTC and a 15-second label loader faced with
180-second shadow probabilities. The active December 17 boundary
does not permit a gap to be filled by an earlier protected source.
For registered replay provide exact per-file UTC ranges and SHA-256
pins, raw source and receipt clocks, book sequence and reconnect
intervals, executable quote prices and sizes on both sides, effective
fee rules, official market terms and settlement receipts. Supply
immutable forecast model digests, target identity, cutoff and lock.
A shadow prediction's horizon must match its label. Export distinct
times for decision, emission and delivery, with clock provenance,
where lead is evaluated. Keep genuine fills optional and separate
from simulated results. Do not join raw rows over the collection gap.
[Latest published recovery evidence](https://github.com/dwayneharrington1991-droid/kalshi-ai-trading-bot/blob/20318a3a22078fa7ad42349e312c5c5ee83c66e0/docs/ROAD94_90270_RECOVERY.md)
[Existing Kalshi scorer handoff](ROAD94_90272_MULTIHORIZON.md#kalshi-replay-handoff)

No independently eligible Kalshi packet was available here. The new
experiments supply no qualifying 94% FLIP, BUY, SELL, MASTER or settlement
result. FIRST 6 MIN, MINUTE-6 FINAL, FINAL 5 MIN, FINAL 1 MIN and Engines
A–K retain their existing protocols. PR #44 hosted tests and secret scan
passed for `27e12e50ca927d0607e969403258d13914241fb3`.
