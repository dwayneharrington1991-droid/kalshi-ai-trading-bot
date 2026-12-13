# ROAD TO 90 command 90229 research handoff

This package builds on `87908d75c73b38e363f198975cd5a0f0a40b1e57` and the already reviewed PR #31 and #32 patches. Preserve those original PR branches. The new changes are above the pinned 90229 base ref. Apply only the new delta if Claude's checkout already contains the earlier packages.

## 1. Independent chronological FLIP qualification

`research_road90_flip_gate_runner` consumes a separately frozen warning model's research forecasts and immutable outcome evidence. The registry must predate qualification, and the model must already be frozen before the qualification phase starts. All new Kalshi phases obey the existing December 17, 2026 18:00 UTC boundary and protected registries. The registry needs `flip_qualification_90229` with the runner's `protocol_sha256()`, epoch `model_frozen_at`, and the exact serialized scope. Scope binds model digest, horizon, dollar price band `[band_low, band_high)`, delivery assumption, 3/5/10/15-second reaction, qualifying 10/15/20-second minimum lead, and the preregistered count of model and price-band comparisons.

The selection policy uses only the first qualified warning per market, scales confidence testing across all thresholds, horizons, delays, lead requirements and declared model-band scopes, and requires the corrected 90% lower bound on both the market and all-success hourly-block summaries. Market observations can still be serially correlated, so these metrics establish a research screen and never a release decision. Repeated warnings stay visible. A true directional change does not count as usable when already developing, late, missing a later quote or no longer executable for one contract at the decision ask. No outcome is inferred from a missing receipt. All onset and coverage evidence must be independently verified upstream.

Each phase folder contains `manifest.json` and `warnings.jsonl`. The manifest binds schema `road90-flip-qualification/1`, `registry_sha256`, `phase`, `scope`, `rows` and `rows_sha256`. Each JSONL row is a serialized `Observation`. Record absence of evidence explicitly. Fit and validate the underlying candidate before producing this packet. The gate runner uses only qualification rows to choose a threshold. The prospective command reads only the released later packet and a checksum-pinned immutable gate artifact.

```bash
export SLEDGEHAMMER_OFFBOX_WORKER=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
export PYTHONPATH="$PWD:$PWD/scripts"
python scripts/research_road90_flip_gate_runner.py freeze \
  --registry "$REGISTRY" --registry-sha256 "$REGISTRY_SHA" \
  --calibration "$QUALIFICATION" --calibration-sha256 "$QUAL_SHA" --artifact "$GATE"
python scripts/research_road90_flip_gate_runner.py evaluate \
  --registry "$REGISTRY" --registry-sha256 "$REGISTRY_SHA" \
  --prospective "$ASSESSMENT" --prospective-sha256 "$ASSESS_SHA" \
  --artifact "$GATE" --artifact-sha256 "$GATE_SHA"
```

The Phase Two learning worker allowlists this as `{"kind":"flip_qualification","name":"<registered job>"}`, packages it as `flip-qualification/manifest.json` and `flip-qualification/warnings.jsonl`, and uses its existing digest-bound state and receipt boundaries. No active scheduler was changed.

## 2. Receipt-time Bitcoin pressure added to the dynamic-price study

Set `dynamic_flip_90222.include_receipted_spot` to true in a newly frozen registry. Supply `--fit-spot`, `--calibration-spot`, and `--assessment-spot` and their respective `-sha256` options. Each folder must have a `road90-spot-receipts/1` manifest and `trades.jsonl`. Bind `registry_sha256`, `phase`, epoch `span`, `source`, `symbol`, `clock: actual_local_receipt`, `aggressor: verified_executed_side`, `continuous_intervals`, `rows`, and `trades_sha256`. Verify and record the covered intervals from the original recorder. A public Binance exchange-timestamp archive alone cannot supply this packet. Trade records include `trade_id`, `event_at`, `received_at`, `price`, `size` and `aggressor` (buy/sell).

The input clock excludes future receipts and gaps. Prefix sums produce executed-flow imbalance, CVD acceleration, spot returns, momentum divergence and trade intensity. Displayed orders stay separate. The matched experiment compares quote-only, book precursors and book plus underlying flow on the same decisions and reports dropped coverage, marginal spot contribution and multiplicity-adjusted comparisons. The whole-range price study continues to include asks above 70¢. Its hypothetical BUY economics now exclude those asks entirely, including from unresolved-loss accounting. No actual orders or net profitability result are implied.

## 3. Separate venue-only rebound preregistration

This study is fixed before any of its outcomes were obtained or examined. It does not use Claude's October 8–16 directional cohorts. Candidate archives are **Binance global BTCUSDT daily trades October 1–7, 2026**, pending checksum and protected-window admission. Fix October 1–3 for fit, October 4–5 for calibration, and October 6–7 for a one-pass untouched assessment. Use the official daily archives and published SHA-256 values. Supply an independently verified protected-window digest and exact intervals, in addition to the repository guard. Do not proceed if either source or admissibility is uncertain.

`research_road90_venue_precursor` uses completed exchange-time seconds, no local receipt claim, both signs and eight FLIP horizons. Its predefined conditions are a prior two-basis-point drawdown, no visible half-basis-point rebound at the decision, then a future half-basis-point onset followed by a separate two-basis-point confirmation. Fixed price-only and price-plus-executed-pressure regularized models use separate probability calibration. A fixed 65% reporting cut and hour-block corrected Brier comparison are frozen before evaluation. Unobserved outcomes stay unresolved. This is a spot Bitcoin decision-level screen with overlapping observations, not evidence of Kalshi repricing, isolated reversal trades or profitable execution.

```bash
python scripts/research_road90_venue_precursor.py \
  --manifest "$ARCHIVE_MANIFEST" --manifest-sha256 "$MANIFEST_SHA" \
  --protected "$PROTECTED_WINDOWS" --protected-sha256 "$WINDOW_SHA" --archives "$ARCHIVES"
```

Manifest schema is `road90-binance-event-rebound-90229/1`, source `binance_global_spot_BTCUSDT_trades`, runner `protocol_sha256()` and `days` mapping exact dates to published digests. Protected metadata supplies `windows` as epoch pairs. The parser checks full archive SHA, UTC membership, contiguous trade sequence and monotone timestamps, bounded gaps and finite positive price/size. The executor received HTTP 403 from both the Binance archive host and the Kalshi public rules path. Raw eligible archives were absent locally. No study was run on actual market data here.

## 4. MASTER and timing audits

MASTER now reports raw and calibrated constituent comparisons on the same resolved MASTER calls, availability separately from score coverage, and paired hour-block intervals when sufficient support exists. Do not rank engines by comparing independently cherry-picked forecast subsets. Existing overlap, staleness, disagreement and abstention gates are preserved.

FIRST 6 MIN nominally compares the BTC reference at opening and opening plus 360 seconds. The recorded implementation can publish from open plus 10–90 seconds and its outcome step waits until +367. A candle ending at the opening does not establish that it was available at the opening. The new audit distinguishes a published shadow call from a strict opening-time input packet and does not change the service.

FINAL 5 MIN predicts official settlement from minute 10. The paper generator accepts quotes up to two seconds early and locks through minute 10 plus ten seconds. The live-experimental window is four seconds and disallows an earlier quote. The existing strict report also disallows the paper quote lead. The audit exposes those provenance classes and anchors settlement at market close even after a late-grace lock. No production code or routing changes.

| Category | Current status |
|---|---|
| FLIP overall, below 10¢, 10/15/20 seconds | No newly verified precision, recall, or usable warning rates. Separate preregistered price-band cohorts and usable-gap evidence required. |
| BUY / SELL | Unvalidated replay with matched market comparisons and conservative after-fee accounting. No newly verified positive expectancy. |
| FIRST 6 MIN | Software timing review. No new independent evidence of skill. |
| FINAL 5 MIN | Software timing review. Previously published minute-10 Kalshi-mid results are reference evidence only. |
| MASTER | Matched score and calibration machinery verified with synthetic data. No new live engine participation or comparative skill measurements. |

Synthetic receipt-index benchmark in the Cloud used 24,000 generated trade records and 1,200 queries. Feature lookup measured p50 0.0049 ms and p95 0.0088 ms; index creation measured 75.97 ms. This does not measure exchange, inference service, or Telegram latency.

The executable-price replay also emits a complete set of six fitted peak-bid quantiles (10, 25, 40, 60, 75, and 90 percent). Quantile crossings are removed by ordered rearrangement in both assessment and calibration. The 40th percentile remains the registered evaluated target. The report measures pinball error and empirical below/at-or-below fractions to expose price ties. Conditional time-to-rebound error is reported separately from target timing and only when sufficiently many calibration events supported that head.
