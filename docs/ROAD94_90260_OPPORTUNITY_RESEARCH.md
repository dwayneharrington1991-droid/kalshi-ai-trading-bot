# Road to 94 command 90260

## Development results

A competing-risk screen tested whether independently forecast upper bid
targets could remain available after a modeled response delay. It exercised
three feature families across three horizons and three fixed warning cuts
(50%, 80%, 94% model probability), with 3/5/10/15-second reaction scenarios.
No candidate issued a warning at any cut. There was no observed retained
target after entry and exit timing checks, even before applying the warning
cuts, at any tested delay.

| Horizon | Development markets | High-upside rows / markets | Median entry / predicted target | Five-second replay dispositions |
|---|---:|---:|---:|---|
| 30 s | 25 | 55 / 15 | 30% / 54.50% | 14 repriced entries, 8 downside first, 29 unresolved, 4 no barrier |
| 60 s | 25 | 176 / 24 | 34% / 60.75% | 36 repriced entries, 16 downside first, 124 unresolved |
| 120 s | 24 | 242 / 23 | 37% / 69.69% | 53 repriced entries, 18 downside first, 171 unresolved |

These medians describe separate price distributions. They are not a
recommendation or a filled trade. The simpler price-and-target features
had the lowest Brier error across these rows. Every resolved example had
a negative target label, so the ranking gives no evidence of meaningful
discrimination. The 60-second resolved subset was 52 of 176 rows. Rows
overlap in the same markets, and low coverage and incomplete observation
preclude an independent precision estimate. Warning coverage was zero.
Precision is undefined. Recall is also undefined because the replay found
no observed retained target. Advance warning, SELL improvement, MASTER
increment, realized fills, and after-fee expectancy were unmeasured.
[Aggregate development results](results/road94_90260_rare_proxy.json)

## Protocol and reproduction

This is a new development question on the previously used licensed July
Polymarket 15-minute quote archive. No new dataset entered this run.
The initial calendar check found no recorded markets in July 9–12.
The final split was set from archive calendar coverage before a risk
model was fitted. July 6–7 fits the price target. July 8–12 fits risks,
with all records in that phase from July 8. July 13–15 checks development
performance across disjoint markets. The prior July 16–19 assessment
was excluded by archive filtering and a separate ingestion guard. Both
token sides are measured on observed books. No outcome metadata or
protected Kalshi recordings were opened.

The upper barrier is the estimated 90th percentile of the future peak
bid, learned only on complete paths in the target phase. A row qualifies
as high-upside research if the estimate exceeds the entry ask by at least
20 percentage points and by at least 50% relative, with entry at or below
70%. The price is not fixed to a particular quote. The scenario allows
two seconds of modeled processing plus manual delay. A quote already
worse than the original ask, an adverse move of five percentage points,
a missing observation or failure of a target bid to persist to the
modeled exit are recorded separately. No samples outside the same
15-minute window can resolve an event.

Each model fits a discrete multinomial hazard over observed 5-second
bins up to the first recorded event in a path. The modeled classes are
target, downside or repricing, unobserved, and event-free. Three nested
models compare price and target level, quote path, and the incremental
contribution of publisher-reported signed trade flow. Cumulative event
probabilities are calculated by multiplying each class hazard by
prior-bin survival. Those scores have no independent calibration claim.
One warning per market is retained across the two token sides at each cut.
The retained quote is an event-clock proxy. The archive has neither
verified quote receipts nor displayed size for this analysis. It cannot
establish executability or real wire latency.

Use the pinned archive and dependencies from command 90254. The output
is append-only by path. SHA-256 of this run is
`815de598b746dd464d12c33a6bf6c55ba7dae3ace3c9e0f35906e7d66139b08d`.

```bash
export PYTHONPATH="$PWD:$PWD/scripts"
export SLEDGEHAMMER_OFFBOX_WORKER=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -m research_road94_rare_opportunities --archive "$JULY_ARCHIVE" --out "$NEW_REPORT"
```

## Percentage display

The draft renders contract entry, bid, ask, exit and target prices as
percentages in Smart Scalp's dashboard, account-confirmed fill notices,
the research preview and the mock research outbox. It preserves fractional
prices such as 0.1%. The numeric payloads, manual-fill conversion, dollar
P&L and probability fields retain their existing semantics. The existing
authorized prediction Telegram policy already renders BUY and SELL target
prices as percentages. Some legacy paper and account-risk message text
still uses cents in the fingerprinted sender. Converting that text requires
a separate versioned release decision. The pinned sender, Telegram policy,
and execution service files retain their original bytes. No notices were sent.

## Kalshi evidence handoff

| Prior work | Evidence required to advance |
|---|---|
| PRs #31–32 dynamic targets, SELL, MASTER | Predicted price paths bound to release and market side, typed target and immutable lock, receipt-clock executable bid/ask with depth at entry and exit, original comparator decisions, full cost model, maturity and eventual observed or unresolved disposition. |
| PRs #33–35 early FLIP and BTC bridge | Continuous receipt-clock order book and verified aggressor trades, independently timed reversal onset, original emission and delivery timestamps, aligned model version and official index context, sufficient unseen event-positive markets. |
| PRs #36–38 tournament and transfer | Independent eligible Kalshi market days and matched baselines. Bitcoin bars, trade-aligned Polymarket captures and modeled lag cannot establish actionable Kalshi precision or recall. |
| PR #39 stage settlement | Pinned KXBTC15M terms and CF Benchmarks index receipt history, actual average samples, expiration value, official outcome, and frozen timestamped comparison calls. |
| PRs #40–41 price paths and calibration | Receipt-clock both-side books with depth, quote continuity and reconnect intervals, no settlement-price substitutions, fee evidence, independent fit/calibration/assessment, documented latency and size-specific execution. |
| PR #42 collective BTC | Actual receipt clocks and verified aggressor side per venue, preservation of independent Coinbase, Kraken, OKX, Bitstamp, Binance.US and global Binance identities, matched Kalshi paths for an end-to-end comparison. |

Use the existing PR #41 Kalshi packet checks and PR #42 venue loader on
a separately preregistered matured cohort. Require the exact recorder
manifest and archive digests from the 77-file inventory before opening
eligible recordings. No verified packet was present in this workspace.
Preserve December 17, 2026 at 18:00 UTC (11:00 AM MST) and every overlapping
protection window. Keep quantitative candidate parameters, limits, and
prior studies frozen.

The new sensitivity helper compares upper and lower BTC shocks around a
frozen official-index fair-value scenario. It reports price response and
the difference from the displayed ask for both sides. It shifts the
unobserved part of the arithmetic average only. Its unit tests establish
the direction of this modeled sensitivity and reject incomplete average
windows. Actual amplification, repricing and quote executability still
require the official-index and receipt-clock source packets.

[Price-path handoff](ROAD94_90254_PRICE_PATH.md)
[Cross-exchange handoff](ROAD94_90258_COLLECTIVE_BTC.md)
