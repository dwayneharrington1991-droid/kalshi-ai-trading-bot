# ROAD TO 90 research handoff for command 90235

Stack this change on PR #34 at `2567f504ef4acbea831aa861a2afcf9ac77c69e3`. PR #34's hosted tests and secret scan both passed. The earlier full local run had 3,690 passes, 43 skips and one failure in the existing 8769 retirement rehearsal. A temporary SQLite WAL disappeared between enumeration and stat. The rehearsal failed closed. This research PR has no service changes. Claude's October 17–23 study and the registered six-quantile and price-interval protocols are separate.

## Matched BTC-to-Kalshi reversal test

The new runner uses the existing bid-drawdown and confirmed-rebound labels. It takes both sides of the same registered Kalshi market, preserves the 5, 10, 15, 20, 30, 45, 60 and 120 second horizons, and reports each existing entry-price band plus a strict below-10¢ slice. It compares bid persistence, historical frequency, price, price plus momentum, BTC-only, Kalshi book, book plus BTC, book plus BTC and official settlement features, and a shallow nonlinear version of the last candidate. Every model scores the identical matched decisions at a given horizon. Use the fit period for weights and scaling, calibration for probability recalibration, and later registered markets for assessment. Repeated opportunities within a market receive inverse count weights for fitting. Three fixed Brier comparisons with market-block bootstrap intervals include family correction across all registered horizons and the two primary price scopes.

The only market label here is the future executable-bid reversal. BTC p5 and p10 are inputs. The official averaging scenario supplies strike distance and modelled uncertainty, with volatility computed from seven actual, receipt-checked reference ticks. It does not provide a settlement outcome or a calibration claim. Quote/depth history supplies momentum and book features. The nonlinear classifier can learn conditional associations between these feature groups. It has no separate executed flow or cross-venue model. Missing BTC or official-index inputs are counted by phase, including stale inputs. They cannot silently become a quote-only match.

The assessment exports probabilities and decision identity to a new private JSONL file without exporting labels in that file. Fit, calibration and assessment packet digests appear in the run report. Precision counts repeat-alert burden, recall counts distinct detected events, and there are separate existing/late, false and unresolved categories. The reaction scenarios require a new Kalshi receipt and a qualified snapshot before onset. They exclude feed-to-Telegram timing because this historical packet has no delivery trace. Their counts are an upper bound on historical entry availability at the assumed delays. No after-fee return or fill claim is produced.

This is a retrospective replay of a preregistered recipe. Its code and upstream BTC model are pinned before the cohort. The bridge weights are fitted from the declared fit and calibration packets when the sealed assessment opens. A future separately frozen, timestamped bridge artifact and independently collected outcomes are needed to establish genuinely prospective skill. No fit or scoring candidate was tested on real matched market rows here. Do not interpret the synthetically exercised forecasts as observed opportunities.

## Packet for Claude's off-box worker

Register new, disjoint 15-minute aligned fit, calibration and prospective spans, all at or after the existing December 17, 2026 18:00 UTC recording boundary and outside every protected or already-examined window. Use the standard `sledgehammer-cohort.v1` schema and the full applicable protected-window inventory. The registry must be pinned before the first fit market. Add `kalshi_bridge_90235` with `protocol_sha256`, `btc_model_sha256`, `btc_frozen_at` in epoch seconds, `rule_document_sha256` and `official_index`. Verify the actual exchange rules and eligible data-licensing terms at capture time. Packet integrity and causal-clock checks do not establish the truth of an exporter assertion about settlement terms or data provenance.

Each phase needs:

- A standard quote manifest and `kalshi.jsonl.gz` with both executable sides and sizes, market/open/close IDs, contemporaneous quote age and fee metadata. Add `quote_clock: actual_local_receipt` to the manifest and preserve the canonical first-market header format required by the existing reader. No settlement payouts or labels belong in the quote archive.
- A separate context directory. Its `manifest.json` contains `schema: road90-kalshi-bridge/1`, `phase`, `registry_sha256`, `span` as two epoch seconds, `model_sha256`, `rule_document_sha256`, `markets_sha256`, `context_sha256` and `context_rows`. Include the exact rule bytes as `rule.txt`, plus `markets.json` as a list of the existing settlement `Rule` fields with terms checked against official per-market metadata.
- `context.jsonl` with one `Context` per ticker and decision epoch. Capture actual `btc_event`, `btc_receipt`, `btc_emitted`, `btc_available`, and the pinned producer's `p5` and `p10`. Never reconstruct `btc_available` from exchange-event time. Include official `reference`, observed averaging-grid ticks in `average`, and the six prior official ticks spaced five seconds apart in `volatility`. Each tick has index, event and receipt clocks and value. Preserve the raw event streams separately for independent replay. A proxy or a historical venue tape without actual local receipts is ineligible.
- Keep the sealed assessment out of reach until the declared release. For execution and profitability research, collect delivery acknowledgements, synchronized quote observations, fresh executable depth, order-book/trade coverage, effective fees and the data needed to replay adverse and unobserved exits. That evidence is also required for the separate price-target study.

Use smaller separately registered windows if phase captures exceed 150,000 decision-horizon combinations or output exceeds 32 MiB. Do not trim a phase after seeing outcomes. Resource preflight rejects Oracle and checks available memory.

```bash
export PYTHONPATH="$PWD:$PWD/scripts" SLEDGEHAMMER_OFFBOX_WORKER=1
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -c 'import research_road90_kalshi_bridge as m; print(m.protocol_sha256())'
python scripts/research_road90_kalshi_bridge.py \
  --registry "$REGISTRY" --registry-sha256 "$REGISTRY_SHA" \
  --fit "$FIT_QUOTE" --fit-sha256 "$FIT_QUOTE_SHA" \
  --fit-context "$FIT_CONTEXT" --fit-context-sha256 "$FIT_CONTEXT_SHA" \
  --calibration "$CAL_QUOTE" --calibration-sha256 "$CAL_QUOTE_SHA" \
  --calibration-context "$CAL_CONTEXT" --calibration-context-sha256 "$CAL_CONTEXT_SHA" \
  --prospective "$ASSESS_QUOTE" --prospective-sha256 "$ASSESS_QUOTE_SHA" \
  --prospective-context "$ASSESS_CONTEXT" --prospective-context-sha256 "$ASSESS_CONTEXT_SHA" \
  --predictions "$NEW_PRIVATE_REPLAY"
```

The Cloud's prior public-archive rejection was not retried. There were no matching market packets under the shared transfer directory at review time. The previously published 5/10 second results measure BTC direction only. This branch adds no verified market precision, recall, after-cost expectancy, price error improvement, or live warning latency.

## Engine participation audit

| Engine | Repository and local artifact evidence | Worker or model evidence still required |
|---|---|---|
| A | Frozen chart model loaded and verified against its pinned digest. Existing emitter expects Coinbase per-second inputs. | Genuine candidate rows with causal feature receipts and a target-matched baseline. |
| B | Frozen toxicity model loaded and verified. Emitter requires executed flow and abstains on stale inputs. | Genuine Coinbase/Kraken flow rows and evidence the forecast reached a worker. |
| C | Seven dev architectures have a committed checkpoint manifest. Each checkpoint file was absent at the configured local path. | Actual pinned checkpoints and valid continuous depth. The manifest's one-level padded models cannot stand in for full-depth models. |
| D | Chronos-Bolt adapter exists. Its cached local weights were absent. | Pinned weights, genuine context and native-horizon calibration. |
| E | Existing SCALP2-P model loaded and matched its pinned digest. It covers its own target-hit horizons. | Receipt-time parity and executable touch versus realized exit evaluation. |
| F | Adapter emits a deliberate abstention because no registered forecast rule is bound. | An eligible derivatives/regime candidate with matched labels. |
| G | Ledger calibration code exists and needs sufficient eligible scored observations. | A checksum-pinned fit cohort and a versioned frozen calibrator for downstream participation. |
| H | Strict minute-10 Kalshi mid reference exists and is documented as a baseline. | Independently calibrated model evidence for FINAL 5 MIN. |
| I | Cross-exchange features exist. Its emitter reports no registered model. | Synchronized receipt coverage and independently validated cross-exchange forecasts. |
| J | Exhaustion feature pipeline exists. Its registered fitting gate remains separate. | Frozen fitted candidate and matched assessment. |
| K | Existing developing-move rule emits a flag with no probability. | A frozen anticipatory reversal model and separately scored causal output. |
| MASTER | Existing runner enforces distinct fit and calibration packets, freezes before the prospective window, and checks the artifact digest before reading matured data. Historical report and model artifacts have distinct scopes. | An authorized ledger proving which versioned producers emitted compatible predictions on the same eligible decisions. |

This inventory records checked-in capabilities and local artifact availability. It cannot establish Oracle worker participation. Keep the existing MASTER runner for its registered targets. The bridge's executable reversal probabilities cannot be pooled indiscriminately with chart profitability, settlement, or hypothetical target-touch probabilities. Existing BUY/SELL, FIRST 6 MIN, FINAL 5 MIN and six-quantile tests are part of regression verification. Their production thresholds, clocks and artifacts have no changes in this PR.
