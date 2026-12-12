# Engines A–K inventory (ROAD TO 90 subtask)

Source of status: `docs/SLEDGEHAMMER1_STATUS.md` (engine table; last dated entries 2026-12-02). Today is 2026-12-11,
so every status below is nine days old unless a later note says otherwise. Source files were checked in this worktree
(`integrate/road90-codex-chain`) on 2026-12-11; line counts and last-commit short hashes are from `git log`.

Several module names in the status table no longer exist under those names (`research_chart2.py`,
`research_candles.py`, `research_regime.py`, `research_cross_exchange.py`, `research_xvenue.py`, `research_flow.py`).
Their current files are listed below. Where no file could be identified, the entry says so.

| Engine | Status at 2026-12-02 (from status doc) | Source files in this worktree | Required inputs (from status doc and code names) | Outputs | Version / timestamps stated in docs |
|---|---|---|---|---|---|
| A Chart intelligence | Implemented in research (CANDLES, CHART2); XEX-CHART2 frozen 2026-12-02 16:08Z; live shadow scanner 2 since 2026-12-02 16:47Z (`dd62219`) | `scalp_chart2.py` (86 lines, last `dd62219`) | Per-second Coinbase prices | Frozen model probability for 300 s, p≥0.70 slice | Frozen artifact `research_artifacts/hznp/xex_frozen_chart2.json`; commit `dd62219` |
| B Order book & executed pressure | Shadow on 8770 since 2026-12-02 05:54Z (`23a9267`); CVD, depth imbalance, walls, toxicity implemented in research | `export_executed_flow.py` (243, `a9e4ec7`), `export_orderflow_records.py` (146, `52adcb5`), `research_order_flow_value.py` (632, `f1fff07`) | Coinbase/Kraken per-second snapshots; executed aggressor flow | Flow export; one-sided share; toxicity score | Commit `23a9267` |
| C Deep LOB models | Data capture installed 2026-12-02 19:08Z (`d1a07de`); trainer ready; LiT/LOBERT assigned to Copilot | `research_engine_c.py` (345, `2c0dbac`), `research_engine_c_examples.py`, `research_engine_c_streamed.py`, `research_road90_engine_c.py` | 10-level Coinbase/Kraken snapshots in `orderbook_levels.sqlite3` (14 d retention), 1 row/s/venue | Models: deeplob_lite, tlob_lite, causal_tcn, lit_lite, lobert_lite, gated_gru, causal_attn (verified this session) | Capture commit `d1a07de`; trainer commit `2c0dbac` |
| D Time-series foundation models | Tested v2 locally (Chronos-2, TimesFM 2.5 zero-shot); no value found | `research_engine_d2.py` (197, `85fb411`), `research_engine_d_chronos.py` | BTC series; Kalshi contract mid path | Zero-shot forecasts; sign agreement | Dec 2 results in status doc |
| E Smart scalping | Continuous shadow scanner (frozen XEX-TOX) on 8770 since `a9a8042`; BUY/SELL/FLIP/CANCELLED formats implemented, NOT deliverable | `research_lower_price_scalps.py` (357, `d5a9389`), `research_scalp_exits.py` (201, `9b1cc01`), `research_scalp_hazard.py` (359, `b42b5d5`), `research_scalp_execution_audit.py` (321, `d5a9389`) | Kalshi contract quotes; 2–5 min bid momentum | Research forecasts; exit-method results (all negative after fees) | Scanner commit `a9a8042` |
| F Regime & reversal; derivatives | Research only for regime features; derivatives collected since 2026-12-02 05:57Z | `derivatives_collector.py` (159, `fd02b38`) | Public Kraken Futures, Deribit, OKX funding/OI/mark; OKX liquidations. Binance blocked (HTTP 451) | Funding, OI, mark, liquidations (WAL store) | Collector started 2026-12-02 05:57Z; regime module NOT identified in this worktree |
| G Confidence & uncertainty | Partial: calibration of live scanners; not calibrated | `research_scanner_calibration.py` (75 lines) | Scanner ledger rows | Reliability and net per signal | Live calibration 2026-12-02 19:00Z: XEX-TOX 91 scored, −3.6¢; CHART2 21 scored, −4.5¢ |
| H Final settlement (minute 10) | Shadow/live research message, Kalshi-mid rule | Not identified by name in this worktree; `research_master.py` (291, `184e9c6`) and `research_master_v1.py` (221, `f53da14`) hold the MASTER rows | Official settlement outcomes; Kalshi mid | Settlement call | Status doc: FINAL5-M no method beat Kalshi price |
| I Cross-exchange | Implemented in research (Coinbase/Kraken lead-lag 1 s); lead gone by 3 s | `xvenue_collector.py` (140, `c36f24c`), `crossmarket_service.py` (112, `5a8eef0`), `export_crossmarket_features.py` (47, `bc828fa`) | Coinbase/Kraken per-second prices | Lead-lag features; flow score in MASTER rows | Lead-lag finding in status doc; Binance blocked |
| J Anticipatory / contrarian | Research: exhaustion + Kalshi lag, 54–57% on Dec 2, no value | No dedicated module identified; no registered study (status doc) | Shared feeds | Candidate features only | None registered |
| K Last-minute flip | Shadow flip monitor on 8770 (`23a9267`); FLIP1 study running since 2026-11-30; Kalshi price better calibrated | `research_flip_k2.py` (216, `44fc153`), `research_last_two_minute_flip.py` (481, `f96cfed`) | Final 120 s trailing contract ask and size; proxy BRTI | FLIP-G and K2 probabilities; Brier vs Kalshi mid | 2026-12-02: 174/300 markets; K2 validation Brier 0.0606 vs 0.0601 for Kalshi mid |
| Master decision layer | Shadow recorder 2026-12-02 19:37Z (`cfbf1e5`) | `research_master.py` (291, `184e9c6`), `research_master_coordination.py`, `research_master_v1.py` (221, `f53da14`), `research_master_v1_frozen.py` | Engine outputs with receipt time; Kalshi bid/ask/mid when fresh | 30 s rows `scalp/master_shadow.jsonl` | Recorder commit `cfbf1e5` |

## Gaps this inventory reveals
- Engine H has no module identified by name. It must be located before it can be inventoried further.
- Engine J has no dedicated module and no registered study.
- Engine F's regime module is not identified in this worktree.
- The status table's module names are stale for A, B, I and F; the files above are the current ones.
- Engine outputs have no common versioned schema yet. That is the next subtask (engine output interface).
- Status is from 2026-12-02. A current status check on the live shadow services is not done here.
