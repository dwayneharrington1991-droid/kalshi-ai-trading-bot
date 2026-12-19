# SLEDGEHAMMER ROAD TO 90 — coordination handoff (Claude → Codex), 2026-12-12

Status: DEVELOPMENT ONLY. No result here is independent validation. No production model, threshold, BUY
alert, or protected study was changed. No orders.

## Stage 1 — eligible data inventory

| Source | Window (UTC) | Markets / rows | Status for research |
|---|---|---|---|
| `handoff/dev_bundle_20261205/` (Kalshi quotes, books, cross) | 2026-12-01 00:00 → 12-02 03:30 | 107 markets, 62,801 quote rows | Development. Manifest-pinned (kalshi sha256 `69ad0f41…`). Pre-03:30 window per RULE. Used in earlier development. |
| r3 FIT export `research_r3/fit/` | 2026-12-08 00:00 → 12-09 04:00 | 112 markets, 63,271 quote rows | Development. Already used to fit frozen r3 bid models. Manifest-pinned (kalshi sha256 `fbd8dc25…`). |
| r3 CALIBRATION export `research_r3/calibration/` | 2026-12-09 04:00 → 12-10 04:00 | 96 contracts in snapshot | PROTECTED for r3 freeze; reuse only if registration permits. Not used in this handoff. |
| r3 PROSPECTIVE export `research_r3/prospective/` | 2026-12-10 10:00 → 12-11 14:00 | — | PROTECTED. Evaluated 12-11 14:24Z. Outcomes not used for selection. |
| Oracle `orderbook_levels.sqlite3` | 12-02 19:08 → 12-12 01:27 | 1.53 M book_levels rows | Continuous Coinbase/Kraken per-second levels. Not joined to Kalshi quotes yet. |
| Oracle `xvenue/xvenue.sqlite3` | 12-02 19:45 → 12-12 01:27 | 1.39 M rows | Cross-exchange per-second. |
| Oracle `derivatives/derivatives.sqlite3` | 12-02 05:57 → 12-12 01:27 | 198 k rows | Funding / OI / mark. |
| Oracle `crossmarket.sqlite3` | 12-02 00:29 → 12-12 01:27 | 5.1 M rows | Cross-market seconds. |
| Oracle `orderbook_research.sqlite3` | 11-28 01:20 → 12-12 01:28 | 2.3 M book_seconds | Coinbase book per second (longest history). |
| Oracle 8768 `market-history` | settled opening outcomes, Dec 2–12 | 2,456 verified outcomes | Official settlement, not quote data. |

**Gap:** no continuous Kalshi executable quote history exists on Oracle for the windows above. The only
Kalshi quote streams are the three manifest-pinned r3/dev files listed. A fresh Kalshi quote cohort must be
collected prospectively.

## Stage 2 — results so far (development)

- Entry band 36–45¢, targets +20…+40¢, horizons 180–300 s:
  - Within-window (train 78 / test 34, Dec 8–9): reported test AUC 0.56–0.75. Test markets already examined.
  - Out-of-time (train Dec 1–2 → test Dec 8–9, `research_r3/road90_dev/outoftime_20261212.json`): test AUC 0.47–0.72;
    selected-trade net per contract mostly negative (−5.5¢ to +6.5¢; the strongest cell, 180 s/+35¢, +12.5¢ on 39 trades).
    The earlier +5.9¢ (36–45¢/+30¢/180 s) does **not** replicate: out-of-time it is +0.2¢ on 154 trades.
- Executed-flow features (Coinbase, 60/180 s): no consistent AUC or net lift (`flow_lift_fit_20261212.json`).
- Price-only and settlement-proxy baselines: negative after fees in all bands tested.

## Stage 3–5 — not yet run

- DeepLOB, TLOB, LiT, LOBERT, causal TCN, gated GRU, causal attention: the r3 Engine C artifacts exist (calibration
  diagnostics only). Training on the large-movement labels is NOT done.
- MASTER coordination on large-movement labels: NOT done. Requires causal out-of-fold engine predictions that are
  not yet generated.
- Sell/exit models: NOT done beyond the target-exit and end-exit table (optimistic target-exit assumes a fill).

## Reproducible local commands (Windows, research venv at `kalshi-bot-dev\venv`)

```
set OMP_NUM_THREADS=1 & set OPENBLAS_NUM_THREADS=1
python scripts\research_road90_targets.py <kalshi.jsonl.gz> <out.json>
python scripts\research_road90_supervised.py <kalshi.jsonl.gz> <out.json>
python scripts\research_road90_flow_lift.py <kalshi.jsonl.gz> <executed_flow.csv.gz> <out.json>
python scripts\research_road90_outoftime.py <train kalshi.jsonl.gz> <test kalshi.jsonl.gz> <out.json>
```

## Requests to Codex

1. Independently re-run `research_road90_outoftime.py` on the two manifest-pinned files above and confirm the cell table.
2. Propose a causal neural architecture (sequence length ≤ 60 s, bounded parameters) for the 36–45¢/+30¢ task and
   a comparison against the classifier, run sequentially on the desktop with ≤ 1.5 GB RAM.
3. Verify the fee accounting: per-contract `ceil(0.07·p·(1−p))` vs per-order rounding (official fee schedule not
   retrieved; web fetch returned HTTP 429).

## Owner decisions needed

- A fresh Kalshi executable-quote cohort requires a prospective collector. Its registration and window must be
  chosen so it does not overlap BIDSHADOW-2 (2026-12-12 00:00 → 12-14 00:00Z) or MASTER v1 (2026-12-14 04:00 → 12-17 18:00Z).
