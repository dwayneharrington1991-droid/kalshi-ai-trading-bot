# ROAD TO 90 — Coinbase and Kraken data inventory (read-only)

Collected 2026-12-11. Method: file names and sizes; SCHEMA-ONLY reads (table and column names) of SQLite files through
read-only connections; no row counts, no venue or time-span queries against the large Oracle databases. No Oracle
configuration was read or changed. No credential values were read into this file.

## Repository (wt-pr21)
- No committed Coinbase or Kraken data files. Code that references the venues:
  - `scripts/export_executed_flow.py`: per-second executed Coinbase/Kraken flow from the raw `trades` table (venues coinbase, kraken).
  - `scripts/export_orderflow_records.py`: order-book and trade records for coinbase and kraken.
  - `scripts/xvenue_collector.py`: configured venues are OKX, Bitstamp and Binance US (trades only). Its header says it is
    used "against Coinbase, Kraken and Kalshi", but Coinbase and Kraken are NOT in its venue list.

## Local research folders (handoff, research_r3)
- `handoff/dev_bundle_20261205/cross.csv.gz`: 499,795 rows; columns ts, product, price, bid, ask, event_ts, received_ts, updates. Products are Coinbase-style (BTC-USD, ETH-USD, XRP-USD, SOL-USD, BNB-USD). The file does NOT name its venue, so the Coinbase attribution is inferred from product naming only. Span 2026-12-01T00:00 to 2026-12-02T03:29 UTC.
- `handoff/xex/cross_seconds.csv.gz` (435,948 rows) and `handoff/xex/cross_seconds_1202.csv.gz` (291,228 rows): same columns and product naming; spans 2026-12-01 00:00 to 23:19 and 2026-12-02 00:00 to 16:00 UTC.
- `research_r3/{fit,calibration,prospective}/xvenue.sqlite3`: table `xv_seconds` with venues binanceus, bitstamp, okx ONLY. Spans 2026-12-08 00:00 to 2026-12-11 13:59 UTC. NO Coinbase, NO Kraken.

## Oracle host (read-only listing and schema)
- `~/dual-ai-alerts/orderbook_research.sqlite3` (4,382,273,536 bytes): tables `book_seconds` (ts, venue, status, mid, spread, bid_025, ask_025, imb_010, imb_025, buy_1s, sell_1s, cvd, top_bid_wall, top_bid_wall_px, top_ask_wall, top_ask_wall_px, event_age, trade_cov_s, large_buy_1s, large_sell_1s), `trade_coverage` (venue, event, at), `trades` (venue, trade_id, event_at_raw, event_ts, received_ts, side, size, price). The export code names coinbase and kraken; NOT queried here (heavy).
- `~/dual-ai-alerts/orderbook_levels.sqlite3` (349,626,368 bytes): table `book_levels` (ts, venue, mid, n, data).
- `~/dual-ai-alerts/crossmarket.sqlite3` (366,166,016 bytes): table `cross_seconds` (ts, product, price, bid, ask, event_ts, received_ts, updates) — Coinbase-style products, venue not labelled; table `cross_coverage` (event, at).
- `~/dual-ai-alerts/xvenue/xvenue.sqlite3` (117,481,472 bytes): tables `xv_events` (ts, venue, event), `xv_seconds` (ts, venue, last_px, vwap, buy, sell, n, max_lag) — binanceus, bitstamp, okx.
- `~/dual-ai-alerts/research/xex/cross_seconds.csv.gz` and `cross_seconds_1202.csv.gz`: same as the local copies.

## What is NOT available
- No Kraken data is present locally. Kraken appears only in export code and in the orderbook_research trades table (per export code, not queried).
- No confirmed Coinbase or Kraken venue coverage or time span: the 4.4 GB database requires an approved, bounded query before any coverage claim.
- Coinbase attribution of the CSV files is by product naming only.

## Next step (needs approval for a bounded read)
- A bounded, indexed coverage query on `orderbook_research.sqlite3` (for example, min and max event_ts per venue on `trades`, limited to a short window), run only after owner approval, because the file is 4.4 GB on a production host.
