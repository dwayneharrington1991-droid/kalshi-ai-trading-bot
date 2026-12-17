# Road to 94 command 90258

## Results

A second exchange's completed minute bars added no demonstrated advantage
over the matched Binance flow model. The 10-second direction test at one
second of assumed extra latency was 52.875% for the combined inputs and
52.754% for Binance flow alone. Brier score changed from 0.249135 to
0.249097. The paired 48-hour block interval for the Brier difference was
−0.000159 to +0.000092. None of the 12 delay-by-horizon comparisons showed a
cross-venue Brier advantage outside its illustrative unadjusted hourly
interval. The observations span two assessment days and are serially
dependent.

| Forecast horizon | Spot directions scored | Momentum accuracy | Binance flow accuracy | Combined accuracy |
|---|---:|---:|---:|---:|
| 5 s | 27,229 | 53.53% | 53.36% | 53.41% |
| 10 s | 28,872 | 52.39% | 52.75% | 52.87% |
| 15 s | 29,419 | 51.88% | 52.41% | 52.54% |
| 20 s | 29,595 | 51.87% | 52.16% | 52.44% |

At 10 seconds the combined model had 15,266 correct and 13,606 wrong
directions. The replay attempted 34,556 matched assessment decisions,
of which 1,116 were flat and 4,568 lacked positive recorded volume at
one of the two price endpoints. No-trade and flat observations are reported
outside directional accuracy. There was no confidence selection on
assessment. With five seconds of assumed extra latency, 10-second
combined accuracy was 51.94% on the same 28,872 directions.
The 10-second combined return forecast MAE was 2.801 basis points (bp),
versus 2.797 bp for zero-change persistence.

A separate average-settlement proxy used the same frozen 10-second
forecast to change the estimated mean of the remaining part of a
60-second Binance average. At 10 seconds before the proxy close,
Brier was 0.004501 for the combined move and 0.005559 for the zero-drift
average on 191 matched proxy windows. At 15 seconds it was 0.012555
versus 0.013021. At 30 seconds the learned move worsened Brier
from 0.027574 to 0.028123. This is a sensitivity check within two
assessment days. The last seconds have most of the reference average
already known, and small Brier differences at that stage cannot establish
advance warnings. The archive has neither official Kalshi index observations
nor Kalshi quotes and outcomes.

Whole-hour spot-return calibration also failed to deliver a narrow,
well-covered interval. For the 10-second combined model, a constant
half-width covered every scored row in 35 of 48 assessment hours (72.9%).
Scaling width with past volatility covered 36 hours (75.0%), and average
width increased from 55.5 bp to 144.3 bp. The intended block coverage
was 80%. These spot widths have no conversion to the 70.2¢ executable-bid
interval from PR #41. Its earlier 15-second and 20-second peak errors,
4.39¢ and 5.38¢, remain the contract proxy evidence for those horizons.
[Prior contract-price work](ROAD94_90254_PRICE_PATH.md)
[Aggregate spot results](results/road94_90258_collective_btc.json)

## Data and method

The new archived input was the publisher-described global Binance BTC spot
second series from November 11 through 15, 2026 UTC. It was matched with
a pinned Bitstamp BTC/USD minute series. The second archive was new to
these calculations. The Bitcoin dates overlap earlier Bitstamp studies,
so this is a chronological retrospective comparison of new seconds-level
labels, without a claim of untouched time periods. Fit used November 11–12,
interval calibration used November 13, and assessment used November 14–15.
Fit and calibration labels mature strictly before their next split.
No protected outcomes or prior contract-price assessment outputs were used.

The Binance table carried `volume` and publisher-reported `buy_vol`.
The study checks their numeric consistency and treats the resulting
imbalance as an archived flow proxy. It does not independently verify
aggressor classifications. It uses no Binance.US data. Bitstamp features
are available only after the minute closes plus a modeled delay, and the
latest Binance close is also delayed. Cross-venue disagreement uses aligned
returns in each venue's own unit. There is no direct USD/USDT price
difference feature. Actual transport latency, short-term leadership,
synchronized trade pressure from multiple exchanges, and contract response
are unmeasured.

The experiment evaluated three learned configurations across four horizons
and three extra delays, or 36 learned model conditions. Fit-prevalence,
momentum, price-only and flow-only baselines share the assessment cases.
The settlement proxy benchmarks its finite-horizon shift against a
zero-drift arithmetic average and the current threshold sign. It changes
only future, as-yet-unobserved contributions to the average. This study
did not estimate 94% opportunity precision, qualification coverage,
FLIP recall, usable warning time, target attainment, BUY or SELL
performance, or after-fee expectancy.

## Reproduction

Use the off-box worker setup from PR #41. The file
`datasets/seconds/btc_seconds_2026-11-11_2026-11-16.parquet` comes from
revision `effe018d9180ed64bbec83a26508184f8ca2cb89`, with Git blob
`9be146b3a94b8f8a1461832260daf1f901b78080`. Its SHA-256 is
`0db5589bf793891bfdf6630bae377790971a8d00b03ff1b64d2cf4fd503fa137`.
The Bitstamp CSV is the unchanged pin from command 90240 with SHA-256
`d3a20645ae9d23a6fe41ad4864ce7a4088f1c713affa12b4c4bb8958b88900c9`.
No raw data is republished with the research results.
[Binance-derived archive and source terms](https://github.com/govinterset-dotcom/polymarket-algos/tree/effe018d9180ed64bbec83a26508184f8ca2cb89)
[Bitstamp provenance](ROAD90_90240_TOURNAMENT.md)

```bash
export PYTHONPATH="$PWD:$PWD/scripts"
export SLEDGEHAMMER_OFFBOX_WORKER=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -m research_road94_collective_btc --binance "$BINANCE_PARQUET" \
  --bitstamp "$BITSTAMP_CSV" --out "$NEW_REPORT"
```

The reported aggregate SHA-256 is
`7d6835078c43c8a8be46c9401caf8ab0de678c6aed092f792620e3c17ec83cd9`.

## Kalshi handoff

Use the command 90254 intake on a separately preregistered matured phase.
Preserve December 17, 2026 at 18:00 UTC (11:00 AM MST), plus the protected
window inventory. This workspace had no verified recording manifest or
authorized official index packet. The adapter, source loader, and unit
tests do not establish live recorder or deployment readiness.

For Stage A, add one independently pinned `road94-collective-spot-receipts/1`
manifest and `trades.jsonl` per venue and phase. The manifest binds the
registry digest, phase, exact span, market symbol, recorder receipt clock,
verified executed aggressor definition, continuous coverage intervals,
trade count and digest. The trade rows use the existing
`Trade(trade_id, event_at, received_at, price, size, aggressor)` format.
`load_feed` checks maturity and disjoint preregistration before intake.
Use `collective_features` with the exact frozen venue list. It abstains
if any listed feed lacks valid fresh coverage at decision time. Symbols
for Coinbase, Kraken, OKX, Bitstamp, Binance.US and global Binance
are explicit and independent. No multisource result can be obtained
from venue aliases or a price-only archive.

For Stage B, the optional `value_scenario` compares a bounded-horizon move
with zero drift using the existing official-index arithmetic routine.
Call it only after the rule and index pass the pinned Kalshi packet checks.
The forecast binds its artifact SHA-256, decision time, input cutoff and
lock time. The projected adjustment affects future average observations
and leaves the observed index samples alone. For Stages C–E, join on
verified market and side, compare to matched quote-only baselines, and
track delay, price, depth, spread, fees, entry survival, downside and exit
eligibility independently. Use the existing reversal and path protocols.
Keep the combined candidate in research until the incremental value,
contract calibration and executable performance all pass their own
qualification requirements.
[Kalshi packet checks](ROAD94_90254_PRICE_PATH.md#kalshi-handoff-for-claude)
