# Verified order-flow capture export

This optional importer builds a new offline comparison from private evidence. OF1 and OF2 keep their original exports and specifications. Claude's subsequent OF3 implementation at `462ee24` supplies its own fixed cohort. Use this stricter importer for a separate cohort or to check independently captured evidence. Do not substitute it into the registered OF3 run.

## Reproduced evidence gaps

- The frozen OF2 aggregate accepted a missing final second and reported zero rather than unavailable for the corresponding 1-second buy volume. An aggregate publication timestamp also appeared in the exchange-event field. These rows cannot establish 1-second or 5-second executed volume or original exchange timestamps.
- The shared older exporter used FIRST 6 MIN's delayed lock as its data cutoff. Only an export with receipts at or before opening is eligible for a strict opening comparison.
- The raw trade helper could miss a conflicting reused trade ID when one copy's event time was outside the feature window. It now checks conflicts among cutoff-eligible receipts before trimming events to the feature window. Identical replays count once. Conflicting receipts after cutoff have no effect on that decision.
- OF3 stores raw executions and trade-channel START/END transitions, and requires a recent aggregate row marking complete coverage. Those fields cannot certify the interval from its last row to the exact cutoff or disambiguate a silent writer crash. Independent exact-cutoff coverage checkpoints are additional evidence for this importer.

## Private input contract

Register a new `isolated_capture` competition before the capture begins. Fix its candidate feature names, windows, comparison cutoff, freshness and evaluation bounds. Supply complete protected market IDs and UTC opening inventories from all required studies, plus OF3 and any later reserved cohorts. OF3 and later exclusions should also be checked against the trusted cohort schedule before producing the private input. Keep the existing OF1–OF3 specs and archives.

Use one JSONL row per labelled opportunity, including those without valid features. Its baseline, target and outcome fields follow `research_order_flow_value.py`. Set `schema` to `verified-order-flow-v1`. Set `families.price` and `families.walls` only when original `event_at`, separate `received_at` and verified numeric values are available. A stale or late record leaves that family missing.

Set `trade_captures` to the Coinbase and Kraken captures. Each requires the product, `channel: "trades"`, raw `trades` as defined by `research_trade_windows.py`, and chronological `coverage` checkpoints. Each checkpoint records `from`, `through`, `received_at`, `session_id` and `gap_free` derived from trusted channel continuity evidence. The chain must cover the entire 300-second lookback in one session on both exchanges. Its last checkpoint must be received at the exact cutoff. Do not reconstruct checkpoints from missing END records, a count of aggregates or from observations received later. Preserve the independent source evidence privately.

Use authenticated SHA-256 values for the capture and the registered spec. Keep all outputs private.

```sh
PYTHONPATH=. python scripts/export_verified_order_flow.py \
  --capture /private/capture.jsonl --capture-sha256 VERIFIED_CAPTURE_HASH \
  --spec /private/registered.json --spec-sha256 VERIFIED_SPEC_HASH \
  --out /private/new-verified-export
python scripts/research_order_flow_value.py \
  --records /private/new-verified-export/records.jsonl \
  --spec /private/registered.json --out /private/report.json
```

The importer validates the existing target label and baseline contract, checks all hashes, and writes a new private directory with the derived features and an audit manifest. The market stays in the assessment denominator when evidence for a feature family is missing. Opening and FIRST 6 MIN use opening as cutoff. MINUTE-6 FINAL accepts cutoffs from +360 through +367 seconds. These checks establish input eligibility. Predictive and economic value require the real matched cohort.
