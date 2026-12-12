# Venue-only research protocol — PRE-REGISTRATION (command 90223)

Committed before any venue-only discovery or outcome is examined.

## Scope
Bitcoin exchange trade and quote data from Coinbase, Kraken, OKX, Bitstamp and Binance.US. Research only. No
Kalshi quotes or outcomes. No trading, no orders, no credentials, no spending.

## Protected windows
- The December 12 to December 17, 2026 18:00Z evaluation span is protected for ALL data, venue-only included, until the
  owner releases it. Data overlapping that span is never discovery, training, calibration or selection data.
- Existing protected_windows.json is honored as well. Data is admitted only when it is clear of every window.

## Eligibility, verified before admission
1. Provenance: source named (collector name, version, or archive path), with capture start and end times.
2. Timestamps: exchange event time and local receipt time both present; receipt lag measured; gaps recorded.
3. Completeness: time-continuous coverage; gaps above 60 s split the series, and no value is forward-filled across them.
4. Resolution: 1-second aggregates are labelled as such. Sub-second precision is claimed only from raw events with
   exchange timestamps at millisecond or better resolution.
5. Any dataset failing a check is excluded and the reason recorded.

## Features and predictions (to be pre-registered per candidate)
Collective pressure (research_road90_collective): pooled buy/sell flow, CVD, cross-venue agreement, dispersion,
trailing volatility. Order-book imbalance only when depth data exists. Each candidate states the target, horizon
and the test before any outcome is examined.

## Accuracy and incremental value
- Bitcoin forecast accuracy is reported as Bitcoin forecast accuracy. It does NOT establish Kalshi accuracy.
- Incremental value: predictions with the candidate feature versus the same model without it, on the same fresh
  outcomes, with the same corrections as in the repricing protocol.

## Not claimed
No profitability, no calibrated probabilities, no Kalshi forecast accuracy from venue-only data.
