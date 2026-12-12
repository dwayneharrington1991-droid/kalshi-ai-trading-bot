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

## Historical search result (90223) — NO ADMISSIBLE DATA FOUND
- Local Kalshi recordings and probe captures begin 12 Dec 2026 about 02:34 UTC: inside the protected span. Not admitted.
- Live captures (xvenue: OKX, Bitstamp, Binance.US, Kraken; Coinbase cross_seconds) began 12 Dec 2026 at 23:23 UTC and
  later: inside the protected span. Not admitted for discovery.
- handoff/dev_bundle_20261205/cross.csv.gz: Coinbase-only, 499,795 rows, 1 Dec 00:00 to 2 Dec 03:30 UTC, 107 markets.
  Provenance recorded in its manifest (repackaged from private scalp extracts). SHA-256 matches the manifest.
  REFUSED: its full time range overlaps two existing protected windows in ~/.kalshi-research/protected_windows.json
  (1,795,996,800 to 1,796,277,600 and 1,796,083,200 to 1,796,601,600). The Kalshi part of that bundle is not used.
- Result: no eligible venue-only discovery data currently exists. Discovery remains blocked.

## Admission log (90224)
- ADMITTED: Binance spot BTCUSDT trades, 15 Oct 2026 (UTC day), for venue-only research.
  - Source: https://data.binance.vision/data/spot/daily/trades/BTCUSDT/BTCUSDT-trades-2026-10-15.zip (public archive, no credentials, no cost).
  - Checksum: SHA-256 540c4776c3d8565548ec78107478428156b712049a984d1953935e7c9bd4cba8, matches the published .CHECKSUM.
  - Protected-window check: the day lies before the earliest protected window (24 Nov 2026 09:45 UTC). Clear.
  - Integrity: 4,346,924 trades; 0 malformed rows; 0 out-of-order timestamps; timestamps in microseconds; largest
    inter-trade gap 8.7 s (no gap over 60 s).
  - Direction: the archive's is_buyer_maker flag gives taker side (taker buy = maker is seller).
  - Venue note: this is Binance (global) spot, not Binance.US. It is listed separately from the Binance.US capture.
  - Totals for the day: taker buy 10,544.519 BTC; taker sell 12,018.627 BTC.
- NOT ADMITTED: the 1-2 Dec Coinbase bundle (overlaps existing protected windows).
- Next (not yet done): pre-registered predictive test of collective-pressure features on admitted days only.
