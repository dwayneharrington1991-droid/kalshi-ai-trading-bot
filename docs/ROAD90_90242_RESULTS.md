# Command 90242 research results

Two historical studies ran. Neither qualifies a trading signal or supports 90% accuracy. The results and ranked top 20 development rows per case are in the [machine-readable results](../research_artifacts/tournament/road90-90242-results.json).

| Study | Implemented and evaluated | Distinct profiles | Reserved assessment |
| --- | --- | --- | --- |
| Marketlens Polymarket BTC 15-minute UP token | 14 feature/model families × 3 fixed operating points × 8 horizons = 336 configuration–horizon evaluations | 42 strategy definitions and 336 distinct case profiles | 2 finalists per horizon, 16 total |
| Bitstamp BTC/USD candle regimes | 10 theories × 5 lookbacks × 4 operating points = 200 configurations across 10 target–horizon cases, 2,000 evaluations | 108 aggregate strategy profiles and 405 distinct case profiles | 10 directional finalists. No candle reversal finalist |

The two counts describe different input tapes and targets. In total 242 strategy definitions were tried, with 150 distinct profiles across the two studies. Case counts include each configured horizon and target. The 90240 July assessment was excluded from the new BTC experiment.

## Real subminute contract FLIP replay

Marketlens, https://marketlens.trade, provided a CC BY 4.0 one-day capture of 96 consecutive June 15, 2026 Polymarket Bitcoin 15-minute markets. The pinned public archive is the trade-aligned compact variant. Book changes between trade events may be coalesced. The included Binance reference is a price tape with venue timestamps. It lacks a separate observed local delivery clock and signed aggressor flags. The contract's own side-coded trade volume is used separately. The compact archive only provides the UP book used here. Results establish no DOWN book, Kalshi, realized fill or net-return evidence.

The runner fits on the first 32 markets, selects candidates on the middle 32, and freezes before reading the last 32. It reuses the existing Sledgehammer reversal label and quote gap logic. The label is a drawdown followed by a separate rebound onset and later confirmation on the one-second reconstructed book, with 5-second decisions. Reconnects, stale quotes and unobserved follow-up break continuity. The development fit was explored against its own sample counts before freezing. A minimum of 25 positive/negative decisions and eight markets per class admitted this exploratory one-day fit. Thresholds were fixed by fit probability quantiles, then selected only on the middle 32. The primary comparison is paired Brier loss against a fitted quote-only baseline on the same resolved decisions. Assessment intervals resample consecutive four-market groups and adjust across 16 planned model/horizon comparisons. Six or seven blocks from one day give limited generalization evidence.

| Horizon and example | Distinct detections / eligible events | Coverage | False or already under way / repeats / unresolved | Median event-clock lead | Fresh asks after modeled 10s / 15s |
| --- | ---: | ---: | ---: | ---: | ---: |
| 10s combined linear | 15 / 30 (50.0% recall) | 59 / 352 (16.76%) | 20 / 2 / 22 | 2s | 0 / 0 |
| 15s quote + book + trade | 12 / 30 (40.0%) | 48 / 349 (13.75%) | 15 / 3 / 18 | 5s | 1 / 0 |
| 20s quote + book + trade | 12 / 30 (40.0%) | 51 / 346 (14.74%) | 17 / 3 / 19 | 6s | 1 / 0 |

The 15-second quote/book/trade candidate had **25% precision** counting repeat and unresolved alerts in the denominator. Its row-weighted Brier loss was 0.15918 versus 0.17493 for quotes alone. Market-mean paired Brier difference was −0.02627 with corrected interval [−0.05431, −0.00313], across 24 resolved markets in six blocks. That suggests useful ranking information within this tape. The brief warning time, low precision, and one-day design prevent qualifying the model. At under 10¢ the 15-second candidate hit zero of three eligible events across 47 decisions in 10 markets. The 10-second combined linear candidate produced one correctly detected event in five alerts on that cheap slice, and no qualifying quote at any modeled manual delay. This is too little evidence for an extreme-price rule. No published assessment fills or live delivery timestamps were used.

The short development-only six-quantile study found a 15-second 40th-percentile peak bid error of 3.00¢ versus 3.54¢ persistence over 315 resolved decisions across 31 markets. The conditional version produced the same score as unconditional residuals on that cell. The 10th-to-90th quantile band covered 81.6% of resolved decisions, and 315 of 689 horizon-eligible decisions resolved under the gap rule. This is development evidence for an anchored quantile target, with no measured gain from price/regime conditioning. At the planned held-out 60/120/180/240/300-second bid horizons the fit phase had zero continuous eligible outcomes. The 60-second assessment had only three resolved decisions, and the other four had zero. No 2–5-minute peak, terminal, minimum bid or BUY and SELL candidate qualified.

## Fresh Bitcoin regime assessment

The Bitstamp API-collected CC BY 4.0 minute file was already pinned in command 90240. This study uses fresh August–September 2026 bars. It uses two August expanding development folds and one frozen September assessment. Closed-bar features cover absolute path and variance-normalized return, signed path asymmetry, volume-weighted return, range failure, volatility and volume transitions, and conditional trend-vs-reversal rules. No unsigned volume was described as signed exchange flow. Neither July nor the protected October and December studies entered this run.

The leading observed September direction result was **6-minute path efficiency**, 22,124 correct / 20,677 wrong / 149 unresolved, from 42,950 opportunities and 100% call coverage. Accuracy on resolved outcomes was **51.69%**, versus **50.66%** for the matched five-minute momentum baseline. Gain of +1.04 percentage points had a familywise day-block interval of **[−0.45, +2.48] pp** across 30 days with calls. No Bitstamp directional candidate passed the corrected interval. There were no qualifying terminal-reversal finalists. This was a locally frozen historical split with no model selection on September outcomes.

## What improved and what remains

- **FLIP.** Quote/book/side-coded prints and an event-clock BTC reference improved some one-day Brier comparisons. The best-supported next test is a simple quote/book/print model on several genuinely new receipt-clock days, with per-event deduplication, after-delay entry evidence, and an explicit minimum usable lead gate.
- **Dynamic targets.** Anchored residual quantiles merit a fresh evaluation on continuous snapshots. The conditional bins did not improve the short candidate here and the full-size target horizons lacked outcome coverage.
- **Direction and MASTER.** The fresh BTC study provides no new verified directional edge. The combined Polymarket tree is a research combination of feature families, not the registered MASTER model. A fair MASTER comparison needs versioned constituent predictions and the same timestamp, target and opportunities.
- **Kalshi BUY, SELL, FIRST 6 MIN, MINUTE-6 FINAL and FINAL 5 MIN.** No eligible synchronized Kalshi book/trade packet with the official settlement and execution receipts needed by those targets was available. No score or status was invented for them. The existing models and protected studies keep their current implementations. This PR adds only private replay research code, tests and aggregated results.

## Sources and reproduction

Screened 68 additional bibliography and tool leads beyond the 57 in the prior source index. The distinction between direct source checks and catalogue leads is in [source notes](ROAD90_90242_SOURCE_NOTES.md). The [input manifest](../research_artifacts/tournament/road90-90242-marketlens-inputs.json) identifies the source commit and every verified parquet SHA-256. Data acquisition checked the published Git blobs. Do not commit the raw files.

For the Polymarket runner, use Python with numpy 2.5.5, scikit-learn 1.8.0 and pyarrow 26.0.1 on the off-box worker. Place the exact manifest bytes at `$PRIVATE_INPUTS/inputs.json`, fetch the named files under the pinned repository revision and event folder and verify their SHA-256 against the manifest. Fetch serially or at most four at a time. The individual market files are capped at 2 MB and the reference at 6 MB. The runner checks actual bytes again at intake. Use a new private state directory for reproduction.

```bash
export PYTHONPATH="$PWD:$PWD/scripts" SLEDGEHAMMER_OFFBOX_WORKER=1
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
PIN=$(python -m research_road90_public_book screen --input "$PRIVATE_INPUTS" --state "$POLY_STATE")
python -m research_road90_public_book assess --input "$PRIVATE_INPUTS" --state "$POLY_STATE" --freeze-sha256 "$PIN"
PIN=$(python -m research_road90_tournament_regimes screen --input "$BITSTAMP_CSV" --state "$BTC_STATE")
python -m research_road90_tournament_regimes assess --input "$BITSTAMP_CSV" --state "$BTC_STATE" --freeze-sha256 "$PIN"
```

The Bitstamp replay used numpy 2.5.4 and writes one bound checkpoint per development case. The exploratory short price diagnostic called the same `dynamic` function with `PRICE_HORIZONS=(5,10,15,20,30,45)`, fitting with `phase(..., list(range(32)))` and measuring only `phase(..., list(range(32,64)))` after the long-horizon support check. It never joined the last 32 markets. These completed assessments are now viewed data for any later selection. No services, models, alerts or orders were changed.
