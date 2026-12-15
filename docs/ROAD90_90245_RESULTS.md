# Command 90245 results

A fresh Bitcoin candle assessment crossed 90% at minute 14 and matched the price-only baseline exactly. The new three-stage FLIP candidate did not qualify. [Development leaderboards and held-out results](../research_artifacts/tournament/road90-90245-results.json)

| Study | New configurations and comparisons | Distinct observed decision profiles | Frozen assessment |
| --- | --- | --- | --- |
| Lead-gated FLIP | 8 feature families × 4 model constructions × 3 operating points, 96 definitions. 22 compatible horizon/minimum-lead cases, 2,112 evaluations. | 550 distinct case profiles and 25 across all cases. | 81 frozen case/candidate comparisons on a separate ten-market sample. Includes baselines. |
| BTC clock proxies | 6 model families × 3 cuts, 18 definitions. Five prediction clocks and targets, 90 evaluations. | 75 distinct case profiles and 18 across all cases. | Ten frozen finalists on a fresh 31-day historical assessment. |

## FLIP timing, both sides

The fit was on markets 1–32 and selection on markets 33–64 of the licensed Marketlens June 15 Polymarket BTC 15-minute UP archive. Markets 65–96 from the previous assessment stayed unopened. A separate, previously unused May 24–25 PolyReplay sample contained recorded UP and DOWN books from ten consecutive Polymarket five-minute markets. Its three SQLite files were checked against publisher Git blobs and SHA-256 pins, opened immutable and read-only, and checked against the protected-cohort guard. This is an external cross-cadence test within Polymarket. [Marketlens CC BY 4.0](https://github.com/marketlenstrade/polymarket-historical-data) · [PolyReplay sample and schema](https://github.com/G0BLINDEV/polymarket-backtester-realistic/tree/6a2940e74f951cbd7d2099170b0d82de95855862/data)

The comparison separates event risk, adequate onset lead, and availability of a fresh quote after reaction. The three-stage probability is their conditional product. Comparators were event-only, a direct reachable-event classifier, and a two-stage event/lead model. Labels reuse Sledgehammer's confirmed reversal and book-gap rules. A stage with fewer than eight labeled examples in either class uses a fit-period prior. The external sample has two recorded books and Binance one-second candles. It does not provide contract trade prints for a matched flow transfer. Archived times are modeled observation clocks, without proof of actual delivery or fills.

The primary objective includes a two-second processing/delivery scenario, five-second reaction, a newly observed ask at or below the decision ask, at least one displayed unit, ask ≤70¢, and arrival before onset. Tested reaction scenarios were 3/5/10/15 seconds. At **45 seconds with 15 seconds minimum lead**:

| Frozen candidate | Correct distinct / false or unusable / unresolved | Coverage | Recall |
| --- | --- | --- | --- |
| Direct book model | 1 / 12 / 7 | 20/20 decisions from two markets | 1/1 reachable event |
| Joint three-stage | 0 / 1 / 3 | 4/20 decisions from two markets | 0/1 |
| Joint event-only baseline | 0 / 1 / 3 | 4/20 decisions from two markets | 0/1 |
| Quote-only event baseline | 0 / 0 / 0 | 0/20 decisions | 0/1 |

The direct model's 5% precision has a descriptive unclustered Wilson interval of 0.89–23.61%. With only two represented markets, this does not establish reliability. The detected DOWN event had 16 seconds of raw archived lead. An observed quote remained after the modeled 10-second manual reaction plus processing, with none after the 15-second reaction. Several horizons found the same event. Across the frozen comparisons, no correctly detected external event had an ask below 10¢. None of the 22 joint three-stage cases produced a distinct hit, and none had sufficient fit examples for all three learned heads. The separate dynamic peak/onset diagnostic lacked enough continuous timely-event paths to be scored. No BUY, SELL, or dynamic target qualified.

The strongest follow-up is a multi-day, receipt-clock experiment that counts covered early onsets and quote survival before fitting another rare-event model. Report simple event, lead, and availability baselines separately. Keep both prior Polymarket assessments out of future selection.

## BTC stage proxies

The pinned Bitstamp CC BY 4.0 archive supplied BTC/USD first-trade opening and closed-minute prices. Fit used February, calibration March 1–15, selection March 15–April 1, and **October 24–November 24, 2026 UTC** was held out. July, September, October 1–23, and protected November windows did not enter the new fit or assessment. Features use completed bars. The opening trade is a feature only after its minute has completed. Targets compare the BTC close at the named horizon against the BTC opening trade. This is a Bitcoin price proxy, without official Kalshi outcome evidence. [Bitstamp source and license](https://github.com/ff137/bitstamp-btcusd-minute-data/blob/95c8e969f43879ab555fb9cea70f0be252b19f88/DATA_LICENSE)

All rows below use 2,970 eligible opportunities per case over 31 days. The baseline is fitted on the same historical sample and scored on identical candidate-selected observations.

| Proxy and best observed finalist | Correct / wrong / unresolved calls | Coverage | Resolved accuracy | Matched gain and adjusted interval |
| --- | ---: | ---: | ---: | --- |
| Opening → first six minutes, common linear | 664 / 646 / 1 | 44.14% | 50.69% | +1.15 pp [−1.40, +3.73] |
| Opening → minute 15, common linear | 399 / 328 / 1 | 24.51% | 54.88% | +3.30 pp [−0.69, +7.35] |
| Minute six → minute 15, common linear | 1,730 / 559 / 2 | 77.14% | 75.58% | 0 pp [−0.58, +0.61] |
| Minute ten → minute 15, common linear | 2,228 / 535 / 2 | 93.10% | 80.64% | −0.29 pp [−1.74, +1.08] |
| Minute fourteen → minute 15, volume/exhaustion | 2,578 / 140 / 0 | 91.52% | **94.85%** | **0 pp** [−0.33, +0.33] |

For minute fourteen, the descriptive day-bootstrap interval for absolute accuracy was **94.14–95.57%**. Positive-class recall was 88.65%. Matched price-only accuracy was also 94.85%, and price alone had better all-opportunity Brier loss (0.06358 versus 0.06494). The post-assessment distance check explains much of the result. Within five basis points of opening the model scored 491/594 (**82.66%**). Beyond 25 basis points it scored 574/574. The baseline had identical correct counts in each band. The distance bands were inspected after assessment and were not used for selection.

The minute-six regime-gated model reduced all-opportunity Brier loss from 0.19277 to 0.18914, but its matched accuracy-gain interval crossed zero. No replacement MASTER, FIRST 6 MIN, MINUTE-6 FINAL, or FINAL 5 MIN candidate qualified for live use. There is no Telegram release from this research.

## Verification and reproduction

44 focused tests passed. The scores above are historical market evaluations, independent of the software-test count. The [research screen](ROAD90_90245_SOURCE_SCREEN.md) lists 82 additional research leads beyond the prior 125 references. It distinguishes catalog and bibliography screening from direct checks.

Use the 90242 Marketlens packet and pinned Bitstamp CSV. Use the PolyReplay sample at revision `6a2940e74f951cbd7d2099170b0d82de95855862` and fetch only `binance_1s.db`, `orderbook_data.db` and `polymarket_data.db`. Each is size- and SHA-checked before opening. The replay used NumPy 2.5.5, scikit-learn 1.8.0 and PyArrow 26.0.1. Use new private state directories. FLIP can resume its per-case screening checkpoints. Finished assessments are immutable.

```bash
export PYTHONPATH="$PWD:$PWD/scripts" SLEDGEHAMMER_OFFBOX_WORKER=1
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
PIN=$(python -m research_road90_lead_gate develop --marketlens "$MARKETLENS" --state "$FLIP_RUN")
python -m research_road90_lead_gate external --marketlens "$MARKETLENS" --polyr "$POLYREPLAY" --state "$FLIP_RUN" --frozen-sha256 "$PIN"
PIN=$(python -m research_road90_btc_clock_stages develop --input "$BITSTAMP_CSV" --state "$BTC_RUN")
python -m research_road90_btc_clock_stages assess --input "$BITSTAMP_CSV" --state "$BTC_RUN" --freeze-sha256 "$PIN"
```

No new independent Kalshi tape with verified official settlement, fills, fees and receipt clocks was admitted. No production state, live forecast, Telegram stream or order was changed.
