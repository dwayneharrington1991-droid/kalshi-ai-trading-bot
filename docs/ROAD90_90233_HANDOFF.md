# ROAD TO 90 review for command 90233

This branch stacks on the exact green PR #33 head `db1ae1ea5d54e48be9199b65a032c3d31f8d7d59` and reads Claude's published results through `e9947e2`. Use the new commits as research deltas. Existing registrations, production code, thresholds, collectors, Telegram gates and scheduled work stay on their current paths.

## Evidence before starting

Claude's published October 15–16 confirmation reports BTC direction accuracy of 58.2% versus 55.5% at 5 seconds and 56.8% versus 55.2% at 10 seconds. Those are two fresh days for the original frozen candidate. They do not provide Kalshi receipt timing or executable fills. October 1–7 rebound results reported corrected intervals crossing zero at every horizon. Price-only 15/20-second warning counts (333/476 and 571/782) described only 2.7% and 4.4% coverage. These thresholds and outcomes were not used to choose settings below. The private raw archives, full manifests and result artifacts were not present in this executor. Treat these as published results, with no independent re-score here.

## Preregistered, fresh BTC rebound experiment

Candidate dates are October 17–23, 2026 UTC, subject to confirmed eligibility and verification that no one has inspected them for this study. Reserve October 17–19 for fit, October 20–21 for calibration and October 22–23 for a single assessment. No data from October 1–16 enters the new experiment. The horizons are 10, 15 and 20 seconds and the inherited price-based candidate and rebound definitions stay identical across model variants. Decision timestamps are end-of-exchange-second historical times. There is no invented local receipt, Kalshi quote, or executable fill.

The price, standard-flow, price-impact-only, price-plus-impact and combined candidates use identical decisions and fixed regularized classifiers. The new family measures prior versus current executed imbalance, opposing flow versus price response, realized price movement per pressure, volatility acceleration and intensity, using two disjoint backward windows. Those are trade-derived features. They provide no full-depth evidence of absorption or a resting wall. Constant and near-duplicate columns are removed using fit rows only within each family (absolute correlation at least .995). In particular, copies of one feature cannot improve the regularization merely by multiplying its coefficients. Calibration has its own dates. The 65% warning cut is fixed. The headline comparison requires the combined model to beat both price and standard-flow baselines on matched resolved Brier loss, with hour-block resampling and correction for all six primary comparisons. Decision counts may include serially dependent warnings. Missing outcomes are explicitly unresolved. This is a venue-only predictive test and supplies no evidence of usable Kalshi warning time.

Use official public archive checksums and a checksum-verified applicable protected-window inventory. The Cloud connection to the archive host returned HTTP 403. A current official Kalshi rules document and independently verified reference data were also unavailable. Use the following only from an authorized, resource-checked off-box worker. Keep the dates frozen. Stop if a period overlaps protection or the record was already used. The script checks the published SHA of each archive, daily exchange time, contiguous trade IDs, gap bounds, and positive finite price and size. The downloader runs serially with finite size and time bounds.

```bash
export SLEDGEHAMMER_OFFBOX_WORKER=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
export PYTHONPATH="$PWD:$PWD/scripts"
VURL=https://data.binance.vision/data/spot/daily/trades/BTCUSDT
mkdir -p "$ARCHIVES"
for i in 17 18 19 20 21 22 23; do
  n="BTCUSDT-trades-2026-10-$i.zip"
  curl -fSL --connect-timeout 20 --max-time 60 --max-filesize 512 "$VURL/$n.CHECKSUM" -o "$ARCHIVES/$n.CHECKSUM.partial" || exit 1
  mv -n "$ARCHIVES/$n.CHECKSUM.partial" "$ARCHIVES/$n.CHECKSUM"
  curl -fSL --connect-timeout 20 --max-time 360 --max-filesize 314572800 "$VURL/$n" -o "$ARCHIVES/$n.partial" || exit 1
  mv -n "$ARCHIVES/$n.partial" "$ARCHIVES/$n"
done
MANIFEST_SHA=$(python -c 'from pathlib import Path; import sys; from research_road90_venue_impact import write_manifest; print(write_manifest(Path(sys.argv[1]),Path(sys.argv[2])))' "$ARCHIVES" "$MANIFEST")
python scripts/research_road90_venue_impact.py \
  --archives "$ARCHIVES" --manifest "$MANIFEST" --manifest-sha256 "$MANIFEST_SHA" \
  --protected "$PROTECTED_WINDOWS" --protected-sha256 "$PROTECTED_SHA"
```

The protected document contains the applicable epoch `windows` pairs. If the dates turn out to be used, retain this unrun registration and create a new preregistration for different dates. Do not replace the dates after looking at results.

## Dynamic executable-price band calibration

This is a new candidate study, separate from the existing six-quantile target. The target price, promotion thresholds and scorer remain untouched. Supply a frozen input model digest and a chosen horizon and target (`executable_peak_bid`, `terminal_executable_bid`, or `minimum_executable_bid`). Calibrate interval miss using the **worst miss per market**, with a predeclared 90% nominal level. Only regimes with at least 20 independent calibration markets receive a local correction, otherwise use the global correction. The assessment reports observed coverage, interval width, unresolved rows and market-level simultaneous coverage. The nominal level is a model design parameter. Chronological, dependent markets can violate the coverage assumptions and must be evaluated as such.

Use a new `sledgehammer-cohort.v1` registry with the preserved December 17, 2026 18:00 UTC boundary and `price_interval_90233` containing `protocol_sha256`, `scope` and `model_frozen_at`. Model and registry must be frozen before calibration begins. The checksum-pinned phase packet contains `manifest.json` and `intervals.jsonl`. Manifest schema is `road90-price-interval-90233/1`; include `registry_sha256`, `phase`, exact `scope`, `rows`, and `rows_sha256`. Each row is a serialized `research_road90_interval_calibration.Row`; provide source-proven opening time, regime receipt before decision, executable labels distinct from settlement payout, and the actual outcome-known timestamp. No production or protected label imports occur in the runner.

```bash
python scripts/research_road90_interval_runner.py freeze \
  --registry "$REGISTRY" --registry-sha256 "$REGISTRY_SHA" \
  --packet "$CAL" --packet-sha256 "$CAL_SHA" --artifact "$FROZEN"
python scripts/research_road90_interval_runner.py evaluate \
  --registry "$REGISTRY" --registry-sha256 "$REGISTRY_SHA" \
  --packet "$PROSPECTIVE" --packet-sha256 "$PROSPECTIVE_SHA" --artifact "$FROZEN" --artifact-sha256 "$FROZEN_SHA"
```

## Warning clock and unresolved validation

`research_road90_warning_clock.measure` separates venue-to-receipt, feature, queue, inference, delivery and manual reaction time for 3/5/10/15-second scenarios. The execution check needs a new OBSERVED quote after reaction, received before onset. A late receipt of a snapshot observed earlier is rejected. This is an independent evidence adapter and does not modify the #33 registered gate. Match actual event and receipt times before using it. No sources were accessed to measure live latency in this session.

FLIP below 10¢ and the 10/15/20-second reports, BUY/SELL economics, FIRST 6 MIN, FINAL 5 MIN and MASTER still have no newly validated market metrics from this executor. The remaining requirements are eligible synchronized Kalshi executable quote/depth and trade receipts, matching official outcomes and contract terms, actual latency evidence, and a fresh research cohort. None of these software improvements authorizes promotion or alerts.
