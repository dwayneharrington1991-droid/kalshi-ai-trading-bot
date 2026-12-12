# Venue-only predictive test of Bitcoin price direction — PRE-REGISTRATION (command 90225)

Committed BEFORE any outcome is examined. Research on Bitcoin price only. Bitcoin prediction accuracy does NOT establish
Kalshi contract-price accuracy. No Kalshi data is used.

## Data (admitted only; see docs/ROAD90_VENUE_ONLY_PROTOCOL.md)
- Binance spot BTCUSDT daily trade archives. Days: 8 Oct to 14 Oct 2026 (7 days), checksum-verified before use.
  Binance global, not Binance.US. Each day must be entirely before the earliest protected window (24 Nov 2026 09:45 UTC).
- Trade time: exchange microsecond timestamps. Taker side from is_buyer_maker (True = taker sold).

## Split (chronological, fixed now)
- Development: 8 Oct to 12 Oct (5 days). Feature choice, model fit and the candidate definition happen here only.
- Validation: 13 Oct and 14 Oct (2 days). Untouched until the single pre-registered test below. No tuning on it.

## Bars and causal features (computed at second t from data at or before t only)
- 1-second bars: last price, taker-buy BTC, taker-sell BTC, trade count.
- Features: net flow over 5 s, 15 s and 30 s; CVD change over 30 s; CVD acceleration (30 s change minus prior 30 s);
  price return over 5 s and 15 s; momentum divergence (sign of price return disagrees with sign of net flow over 15 s);
  trade-count spike (z of count over the last 60 s); buying and selling exhaustion as the rolling extreme of net flow.
- Lookback: no feature uses data older than 60 s.

## Targets and exclusions
- Horizons H in {5, 10, 15, 20, 30, 60, 120} s. Target y = sign(price(t+H) - price(t)); zero moves excluded.
- Decision times: every second t such that t-60 s and t+H both lie inside the same day. The last 120 s of each day is
  excluded so no outcome crosses a day boundary.

## Models and comparisons (fixed now)
- Baseline (no model): predict the sign of the 15-s price return (momentum persistence).
- Candidate: logistic regression on the features, fit on development days only, one model per horizon. Features
  standardized using development statistics only.
- Single test: directional accuracy of candidate minus baseline on validation days, per horizon, with a
  block-bootstrap 95% interval (block = 60 s, 1,000 resamples, fixed seed 225).
- Multiple comparisons: Bonferroni over the 7 horizons.
- Claim rule: the candidate is reported as adding predictive value at horizon H only when the lower bound of the
  corrected interval for the accuracy difference is above 0. Otherwise: no demonstrated incremental value.

## Reporting
- All horizons, both models, both periods, side by side: n, accuracy, difference, interval, corrected verdict.
- Reported with the number of days and decisions. Results stored locally.

## Not in this test (and not claimed)
- FLIP reversal-onset warnings, Kalshi repricing, Kalshi target-hit accuracy, after-fee economics, and any
  actionable alert. Those need their own pre-registrations.
