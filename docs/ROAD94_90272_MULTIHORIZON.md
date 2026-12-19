# Road to 94 command 90272

## What the spot replay found

The study added a new finite-horizon reversal and target-timing experiment.
It evaluated 20 learned conditions across ten horizons and two nested feature
families, with four manual-delay scenarios. The dynamic distance for a
meaningful spot move came from a fitted peak quantile with a five-basis-point
minimum. A prior adverse move competed with the target. Candidate decisions
require an existing move in the opposite direction. The trough or peak before
crossing provides a retrospective onset proxy. A hit earns actionable credit
only if the warning leaves at least ten seconds after two seconds of modeled
processing and the manual reaction. This model predicts spot events and cannot
identify a contract fill or a Kalshi reversal.

| Horizon | Conditional peak MAE | Pooled peak MAE | Flow target Brier | Fit-prevalence Brier |
|---|---:|---:|---:|---:|
| 20 s | 3.97 bp | 3.98 bp | 0.1648 | 0.1939 |
| 60 s | 6.81 bp | 7.20 bp | 0.2381 | 0.2477 |
| 120 s | 10.75 bp | 11.41 bp | 0.2110 | 0.2106 |
| 180 s | 13.94 bp | 14.62 bp | 0.1940 | 0.2003 |
| 300 s | 18.34 bp | 19.76 bp | 0.1484 | 0.1559 |

Peak errors use matched complete paths, with the same five-basis-point floor
on each forecast. Target Brier uses resolved cases only. At 60 seconds the
conditional timing error with archived flow was 11.37 seconds on 808 observed
hits, versus 12.40 seconds for the fit median. At 120 seconds the timing model
worsened error from 19.07 to 22.18 seconds. Archived flow did not consistently
beat price features. For example, at 120 seconds the price-only Brier was
0.2103, better than the model with flow.

At 120 seconds the price-only model's 50% cut selected 179 of 374 eligible
15-minute spot blocks. With five seconds of manual reaction it caught one of
18 blocks with an observable actionable event. That is 0.56% precision on
all warnings and 5.56% recall. There were 30 observed wrong or unusable
warnings and 148 unresolved. The unadjusted exact binomial interval is
0.014% to 3.07% as a diagnostic. It assumes independent warnings, which
the replay does not establish. The single qualifying warning had 19 seconds
of modeled usable lead and reached its target at 43 seconds. Across all ten
horizons, neither model got an actionable detection at the 94% cutoff under
any tested delay. The event rate and precision cannot be independently
estimated for Kalshi from this study. There are four retrospective assessment
days, and adjacent blocks share inputs and outcomes.

At the 120-second horizon, 11,564 of 13,399 candidate decision rows had an
unobserved section before the first event could be established. The archive
has one-second buckets, but a bucket without positive traded volume does not
prove a continuous price path. Such gaps remain unresolved. In particular,
selection cannot claim a high rate by dropping unresolved warnings.
[Full metrics](results/road94_90272_multihorizon_spot.json)

## Data and reproduction

The public, publisher-described global Binance archive is from
`govinterset-dotcom/polymarket-algos` at revision
`effe018d9180ed64bbec83a26508184f8ca2cb89`. The file
`datasets/seconds/btc_seconds_2026-10-27_2026-11-12.zip` actually contains
1,296,000 consecutive one-second buckets from October 27 through November 10,
2026 UTC. This archive was new to the seconds-level experiment. Some dates
overlap earlier Bitstamp minute research. No prior outcome was opened to
choose these models, and this is a retrospective spot assessment.
The archive provides publisher-reported buy volume, with neither independent
aggressor verification nor an actual receipt clock. Binance.US, Kalshi,
individual account data and exchange lead are absent.
[Archive and data terms](https://github.com/govinterset-dotcom/polymarket-algos/tree/effe018d9180ed64bbec83a26508184f8ca2cb89)

The first five days fit the peak target. The next three fit target-hit and
conditional timing models. The next three fit isotonic calibration where
supported. The final four remain chronologically separate for assessment.
Model labels are resolved only within their phase. The development observation
clock is the completed second. The fit baseline is the prevalence of resolved
hits. Both models share the frozen target and use identical test rows. The
rate thresholds were fixed at 50% and 94%, and the first warning per 15-minute
block is retained. A spot block is a grouping unit, with no settlement label.

Use Python 3.12, NumPy 2.5.4, scikit-learn 1.8.0, SciPy 1.18.1 and PyArrow 26.
The script pins the archive SHA-256 and refuses to overwrite output.
The aggregate SHA-256 is
`2f00ac3708bd56c06d50e8981e6523e572acde92c7d99f3490ae8b2186f469b5`.

```bash
export PYTHONPATH="$PWD:$PWD/scripts"
export SLEDGEHAMMER_OFFBOX_WORKER=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -m research_road94_horizon_precursors --archive "$ARCHIVE" --out "$NEW_SPOT_REPORT"
```

## Kalshi replay handoff

The new research-only scorer uses the PR #41 intake, registry, immutable
forecast evidence and official fee multiplier. It validates them before
scoring the matured prospective phase. The verified recording packet was
absent from the shared workspace during this run. The December 17, 2026
18:00 UTC boundary remains in effect alongside every protected window.
No collector, scheduler, Telegram, CI configuration or release gate changed.
PR #43 already includes the browser correction at
`b76aac0f9d4087c702d155ac27ab22fdc44befbc`, with passing hosted checks.

In the pinned registry for this separate study, set
`road94_multihorizon.slippage_fraction_per_fill` and
`road94_multihorizon.protocol_sha256` before opening the assessment window.
Obtain the source digest from
`python -c 'from research_road94_horizon_kalshi import protocol_sha256; print(protocol_sha256())'`. Each archived bid-path forecast in the PR #41 evidence
must include its original `entry_limit`, `target_price`,
`target_hit_probability`, and `time_to_target_s` in addition to the existing
market identity, horizon, input cutoff, model digest, and lock fields.
Those inputs carry native price fractions internally. Human-facing
contract prices remain percentages. No price should be inferred from an
expired quote or from settlement. The scorer refuses to replace its report.

```bash
python -m research_road94_horizon_kalshi --registry "$REGISTRY" \
  --registry-sha256 "$REGISTRY_SHA" --quotes "$QUOTES_DIR" \
  --quotes-sha256 "$QUOTES_MANIFEST_SHA" --evidence "$EVIDENCE_JSON" \
  --evidence-sha256 "$EVIDENCE_SHA" --out "$NEW_KALSHI_REPORT"
```

The quote simulation separates unavailable decisions, missed entries,
unresolved paths, downside and retained targets. All attempts require the
same entry limit and displayed depth. The dynamic target/stop exit is
compared with a shared-entry deadline control wherever both are priced.
The scorer reports after-fee and after-slippage simulated dollars, target
attainment, conditional timing error, and usable reversal lead. Tape recall
is explicitly confined to eligible reversal events represented in the
candidate ledger. Wire delivery, queue position and actual fills require
additional evidence. This path does not use the spot model as a Kalshi
prediction and did not score actual Kalshi BUY, SELL, settlement or MASTER
outcomes. Existing Engine A–K and stage-specific protocols are preserved.

[Original intake requirements](ROAD94_90254_PRICE_PATH.md#kalshi-handoff-for-claude)
