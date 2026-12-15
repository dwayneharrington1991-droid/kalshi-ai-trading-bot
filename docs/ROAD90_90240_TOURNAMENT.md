# Road to 90 command 90240 tournament

## What ran

The executable Bitcoin runner lives in `scripts/research_road90_tournament.py`. It ran a first batch of 25 configurations and expanded to 100 definitions across two targets and five horizons. The 1,000 configuration–target–horizon evaluations produced **221 distinct case-level decision profiles** and **50 distinct profiles across all cases**. Fifty definitions produced duplicate development actions somewhere in the aggregate equivalence classes and are not counted as additional distinct configurations. Of 1,000 case evaluations, 13 passed the development gate and 987 did not. Twelve directional cases advanced after the three-per-case cap. There was no reversal finalist. See the top 20 distinct development profiles where available and all 12 assessment rows in [the results artifact](../research_artifacts/tournament/road90-90240-bitstamp-summary.json).

The public data is **Bitstamp BTC/USD minute data, github.com/ff137/bitstamp-btcusd-minute-data**. The API-collected updates portion is CC BY 4.0. Use the UTC candle opening plus 60 seconds as the earliest modeled availability of a completed candle. The protocol treats zero-volume minutes as unverified and removes any candidate with incomplete preceding 30-minute history. Missing future windows and flat directional outcomes are unresolved. This public OHLCV file supplies no transport receipt, aggressor direction, full-depth states or execution prices. The volume interaction is unsigned traded volume multiplied by a signed price change. It does not measure executed buy or sell pressure. Repository commit, Git blob, licensed source and SHA-256 are frozen in the report. [Dataset](https://github.com/ff137/bitstamp-btcusd-minute-data/tree/95c8e969f43879ab555fb9cea70f0be252b19f88) · [Data license](https://github.com/ff137/bitstamp-btcusd-minute-data/blob/95c8e969f43879ab555fb9cea70f0be252b19f88/DATA_LICENSE)

Development uses an initial April 15–May 15 fit and three expanding forward windows from May 15 through July 1, 2026 UTC. July 1–August 1 is read only after freezing the shortlist from development. The freeze digest is `b493b41d4c7b4a0b5721aaac187318f6dc0a67bcddbd67ea8a1651e4af10c76c`. This is a locally frozen historical separation. It is not a third-party preregistered prospective trial. Every developmental promotion required at least 5% coverage and positive matched accuracy gain per opportunity in all three forward windows. At holdout, uncertainty is a paired day-cluster bootstrap with Bonferroni correction across the frozen finalists. Thirty-one calendar days provide limited regime evidence and adjacent days may be dependent.

The five executable signal families are trailing log return, channel location, return acceleration, return divided by log high-to-low range, and return interacted with volume. Every feature family is evaluated at 3/5/10/20/30-minute lookbacks and four fixed confidence cuts, with fit-only empirical probability bins and prior shrinkage. The matched baseline is a fitted five-minute momentum classifier for direction and a signed latest-minute move for reversal. Terminal reversal means a return of at least three basis points opposite the prior five-minute move, conditional on that move having magnitude at least five basis points. It does not label the onset or highest tradeable price. The resolution supports 60 and 120 seconds, plus 5/6/15-minute BTC endpoints. The existing 5–45-second FLIP, sub-10¢ Kalshi labels and receipt-clock bridge are preserved and were outside this run.

## Assessment findings

| BTC direction candidate | Correct / scored | Calls / decisions | Matched baseline accuracy | Accuracy gain and adjusted interval |
| --- | ---: | ---: | ---: | --- |
| 5m, 30m channel location | 3,169 / 5,817 (54.48%) | 5,855 / 44,542 (13.14%) | 54.13% | +0.34 pp, [−0.49, +1.28] |
| 6m, 30m channel location | 3,159 / 5,834 (54.15%) | 5,858 / 44,541 (13.15%) | 54.08% | +0.07 pp, [−0.29, +0.40] |
| 15m, 30m range-normalized return | 2,923 / 5,588 (52.31%) | 5,588 / 44,532 (12.55%) | 49.18% | +3.13 pp, [−3.05, +9.93] |

All 12 adjusted intervals span zero. The two channel-location variants issued no UP calls and have zero positive-class recall. The 15-minute selective range result has the largest observed gain, considerable uncertainty, and an all-decision Brier score of 0.24985 versus 0.25001. These results do not establish a winning direction strategy. No pattern established a reversal or execution advantage. Do not select new settings on July.

## Next hypotheses in research order

1. **FLIP, untested in this run.** Test small time-causal change-point and flow/price-response features against executable quote momentum and persistence. Require a separate precursor/opportunity clock and onset/confirmation clock. Standard pressure alone had no demonstrated incremental effect in the published October 1–7 BTC reversal study. Historical candle-defined terminal reversal yielded no finalists here. [Order-flow imbalance](https://doi.org/10.1093/jjfinec/nbt003) · [Queue imbalance](https://arxiv.org/abs/1512.03492)
2. **BTC direction, weak previous evidence to reproduce.** The existing frozen venue test reported 58.2% versus 55.5% at 5s and 56.8% versus 55.2% at 10s on different tick data. These are prior Bitcoin results. The new minute study supplies no independent support for those second-level signals. Test receipt-time cross-venue residuals against spot-only and Kalshi-only baselines on an unused matched cohort. [Previous scoreboard](ROAD90_SCOREBOARD.md) · [Bridge runner](ROAD90_90235_HANDOFF.md)
3. **Dynamic price, untested in this run.** Separate peak, terminal, and minimum executable bids. Compare anchored quantiles plus held-out coverage correction to persistence. Count missing targets and distinguish settlement from executable bids. [Interval protocol](ROAD90_90233_HANDOFF.md) · [MAPIE](https://github.com/scikit-learn-contrib/MAPIE)
4. **BUY and SELL, untested in this run.** Prioritize fresh side-specific asks and full-size bids, queue and reaction delays, explicit missing fills and opposing execution barriers. Compare matched opportunities under 3/5/10/15-second delays with historical fee receipts. [Execution models](https://github.com/nkaz001/hftbacktest) · [Existing handoff](SLEDGEHAMMER_ROAD90_HANDOFF.md)
5. **MASTER, untested in this run.** Fit weights on forward out-of-fold, target-matched outputs only. Compare with each constituent on identical opportunities and require an independently calibrated disagreement gate. The first six minutes, final five minutes, and final seconds need distinct targets and clocks. [Existing model system](ROAD90_90235_HANDOFF.md)

## Source screening and data access

The companion [source index](ROAD90_90240_SOURCE_INDEX.md) records research tools, publisher metadata, mathematical references and candidate methods. The external Kraken, Coinbase, OKX, CryptoDataDownload, Hugging Face and arXiv probes were denied by the environment network proxy. GitHub was reachable. The Bitstamp file was read actually and checked against its published Git blob before the local SHA-256 was pinned. Coin Metrics' repository is an aggregate-data candidate without the necessary verified quote chronology. The licensed Marketlens sample has real Polymarket books for one BTC day, which could support separate venue-specific diagnostics with its own rules and splits. This run did not use it. It is not Kalshi data. The 107-market Kalshi packet remains excluded by the existing guard. Exact official Kalshi terms and usable new execution evidence remain unresolved. [Coin Metrics](https://github.com/coinmetrics/data) · [Marketlens sample and terms](https://github.com/marketlenstrade/polymarket-historical-data) · [Verified prior inventory](ROAD90_90237_EXECUTION_HANDOFF.md)

## Reproduction

Use the approved off-box worker and a new private state directory. The runner checks the exact downloaded file SHA-256, bounds rows and bytes, verifies the registered exclusions, separates the assessment from screening, resumes immutable per-case checkpoints and refuses to replace the final result. The published results above are held-out for this run and must be treated as already viewed for future candidate selection. No new charges, deployment, alerts or trading.

```bash
export PYTHONPATH="$PWD:$PWD/scripts" SLEDGEHAMMER_OFFBOX_WORKER=1
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
curl -fSL --max-time 90 --max-filesize 60000000 \
  https://raw.githubusercontent.com/ff137/bitstamp-btcusd-minute-data/95c8e969f43879ab555fb9cea70f0be252b19f88/data/updates/btcusd_bitstamp_1min_latest.csv \
  -o "$BITSTAMP_CSV"
test "$(git hash-object "$BITSTAMP_CSV")" = d92e9e5201c7f09383c601fad565e3a7e268c751
python scripts/research_road90_tournament.py screen --data "$BITSTAMP_CSV" --state "$PRIVATE_STATE" --count 25
python scripts/research_road90_tournament.py screen --data "$BITSTAMP_CSV" --state "$PRIVATE_STATE" --count 100
PIN=$(python scripts/research_road90_tournament.py freeze --data "$BITSTAMP_CSV" --state "$PRIVATE_STATE")
python scripts/research_road90_tournament.py assess --data "$BITSTAMP_CSV" --state "$PRIVATE_STATE" --frozen-sha256 "$PIN"
```
