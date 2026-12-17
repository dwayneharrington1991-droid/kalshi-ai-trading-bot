# Command 90246 evaluation and December 17 intake

PR #38 at `c568aa77b09888ee9ac8a1f504476583e27fa099` passed hosted run 49469418100. The latest visible Claude integration remains `13324c8b6453bc8ffc2c4ef0c1944a22658dc58b`. The prior tournament results and exact study windows are retained. [PR #38 CI](https://github.com/dwayneharrington1991-droid/kalshi-ai-trading-bot/actions/runs/49469418100)

## Fresh historical evidence

The six predeclared probability candidates used October–November 2025 Bitstamp BTC/USD one-minute bars to fit, December to calibrate, and the never-used **January 1–February 1, 2026 UTC** slice to assess. The source file is the existing pinned CC BY 4.0 Bitstamp archive. There are 18 model-stage evaluations and two price-distance views of each, with simultaneous correction across the 36 cells. Assessment had **2,793 opportunities across 31 days** per stage. Terminal labels use BTC close relative to the first opening trade. These are Bitcoin proxies and do not use the October–November 2026 assessment or any Kalshi labels. [Bitstamp archive](https://github.com/ff137/bitstamp-btcusd-minute-data/tree/95c8e969f43879ab555fb9cea70f0be252b19f88)

| January observation | Correct / wrong / unresolved calls | Coverage | Matched result |
| --- | --- | --- | --- |
| Minute 6 short reversion, all opportunities | 1,670 / 466 / 53 | 78.37% | **78.18%** resolved accuracy, equal to fixed-volatility price baseline on selected rows. Positive recall 62.08%. All-resolved Brier 0.18051 vs 0.18572. Day-mean paired change −0.00579, adjusted interval [−0.01091, −0.00073]. |
| Minute 10 volatility blend, within 5 basis points | 449 / 185 / 28 | 67.28% of 984 opportunities | **70.82%** resolved accuracy, equal to matched baseline. Brier 0.22061 vs 0.22606. Adjusted paired interval spans zero. |
| Minute 14 rolling diffusion, all opportunities | 2,598 / 172 / 23 | 100% | **93.79%** resolved accuracy, equal to matched baseline. Positive recall 93.84%. Brier 0.05098 vs 0.05283. Adjusted paired interval spans zero. |
| Minute 14 rolling diffusion, within 5 basis points | 724 / 131 / 20 | 100% of 875 opportunities | **84.68%** resolved accuracy, equal to matched baseline. Brier 0.11815 vs 0.12484. Adjusted paired interval spans zero. |

The prior 94.85% finding generalizes as a strong late BTC threshold-distance baseline. Both January minute-14 candidates made confident calls at the 60% bin-calibrated cut. Accuracy was lower near the strike, and the empirical residual model's near-strike improvement in Brier had an interval spanning zero. The minute-six Brier gain merits a repeat on another unused cohort. It did not improve directional classifications on the matched calls and does not qualify a settlement alert.

### FLIP bottleneck measured

Replayed only the first 64 already-designated development markets of the receipt-free Marketlens archive. Neither prior Polymarket assessment entered the rerun. At the 20-second horizon the fit split contained 300 decision rows with 116 unresolved outcomes, **27 distinct events with some advance lead, two with at least 10 seconds, and zero** with a fresh same-or-better ask after the two-second pipeline and any of the four reaction scenarios. Selection had 687 opportunities with 227 unresolved, **66 advance events, 14 with at least 10 seconds**, and **7, 7, 4, 1** surviving events at 3/5/10/15-second reaction respectively. There were zero surviving sub-10¢ events in both splits. These are feature-independent counts from archive clocks, not alerts, fills, or realized after-fee returns. They isolate insufficient labeled lead and quote survival before probability-model selection. They cannot establish that missing depth/flow or estimation error played no role. The prior external one-event result remains unchanged, with no new independent FLIP precision, recall or dynamic target claim. [Marketlens archive](https://github.com/marketlenstrade/polymarket-historical-data)

## December 17 at 18:00 UTC / 11:00 MST

**Software intake is verified. Actual capture, model freeze, and evaluation are blocked here.** This worker was checked before 18:00 UTC. Its shared inbox had no finalized exports, no collector or prediction/learning process was observed locally, and the Cloud environment showed no configured outbound identity for the production worker. Kalshi market API, Kalshi docs, and the CF Benchmarks BRTI page returned proxy HTTP 403. I could not verify the active contract terms, latest production release, live prediction freshness, or scheduler state. The previously examined 107-market export remains excluded. The public October Kalshi sample overlaps the previously used October ranges and has no authoritative expiration-value column. No additional eligible Kalshi raw data was admitted. [Contract source policy](KXBTC15M_RULE_SOURCES.md)

The actual registry guard accepted a read-only date probe for December 17 18:00 through December 18 04:00 under the checked inventory. That result verifies a window calculation and supplies no capture, sample sufficiency, or permission to reuse any other trial's rows. Existing reserved proposals remain authoritative for their own protocols. The new official model's protocol digest can be generated from its source with `protocol_sha256()`. Leave the new actual registry unsigned until the collector provides the exact official sample grid, independently pinned packet provenance, and independently approved nonoverlapping phases. No trained artifact has been certified or frozen for a live trial by this branch.

| Study | Executable path | Required evidence |
| --- | --- | --- |
| FLIP 5–120 seconds, including 10/15/20 and price bands | Existing `research_road90_flip_gate_runner.py` and off-box learning job | Registered version and freeze evidence, immutable ticker/side/decision/emission, pre-onset label and confirmation, coverage clock, event and local receipt clocks, delayed same-side executable ask and displayed quantity, freshness and reconnect evidence. Archive completeness and qualification are evaluated per scope. |
| Dynamic executable prices and intelligent BUY/SELL | Existing dynamic FLIP, interval, and executable sell runners | Both books with observed and received clocks, executable size-qualified bid/ask paths, gap and expiry evidence, locked prediction and model version, official payout when relevant, fee rules and independent fills where measuring realized P&L. |
| MASTER, opening, FIRST 6 MIN, MINUTE-6 FINAL and FINAL 5 MIN | Existing stage runners and MASTER learning job | Target-specific frozen producers, source clocks, immutable predictions, separately bound market/native BTC labels and settled results, plus checksum-pinned assessment input. |
| FINAL 1 MIN and official settlement comparison | New `research_road90_official_settlement.py` | Kalshi market/series metadata received before decision, matching rule fingerprint and official grid offset, fresh official BRTI event/receipt times and 31 consecutive volatility observations, observed suffix of the 60-second averaging window, official final result and expiration value bound to the same ticker and fingerprint, and timestamped quote/production/MASTER comparators with matching target. |

The official scenario runner uses the checked-in Kalshi rule parser, exact Decimal threshold comparisons and the existing independent Brownian averaging model. It refuses late index or comparator evidence, duplicate markets or contradictory results, unverified settlement math, and sealed assessment reads. It compares identical market-stage rows against last-reference direction, quote midpoint, or version-pinned production and MASTER. It reports Brier loss, counts, coverage and adjusted day-block effects where enough days are present. The independent average scenario is a distribution assumption with **unverified live calibration**. No actual official Kalshi result was scored in this run.

### Actual operational status checked here

| Component | Evidence and status |
| --- | --- |
| Engines A, B, E | The local pinned model loaders and checksums passed for A, B and E. No current worker activation, fresh inputs or emitted records were observed in this environment. |
| Engines C, D | Loader code and checkpoint manifest exist. Zero C checkpoint files and no D cached checkpoint were present locally. Production availability remains unverified. |
| Engines F, G, H, I, J, K | Repository implementations cover deliberate abstention, ledger calibration, minute-10 quote reference, cross-venue input, experimental exhaustion, and developing-move flags respectively. Live installation, state, and scoring are unverified. |
| MASTER and shadow predictions | Forecast, immutable artifact and replay paths tested. No current production process or live prediction/outcome packet available from this worker. |
| Automatic learning | The existing runner processed a checksum-bound, metadata-only off-box fixture through an actual `WAITING_FOR_CALIBRATION` tick. At a simulated released-calibration clock it correctly reported `WAITING_FOR_INPUT`. No real scheduler, fitting job or deployment was running on this worker. |
| Collectors, ledgers and scoreboard | No current Kalshi or BTC recorder, prediction/outcome ledger, or live scoreboard available in this environment. Earlier published measurements are historical. |
| Telegram | Local tests verify predictive-gate defaults, freshness, deduplication and retry. Live delivery and the latest per-category authorizations are unverified. |

## Rerun entry points

```bash
export PYTHONPATH="$PWD:$PWD/scripts" SLEDGEHAMMER_OFFBOX_WORKER=1
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
PIN=$(python -m research_road90_threshold_proxy freeze --input "$BITSTAMP_CSV" --state "$BTC_STATE")
python -m research_road90_threshold_proxy assess --input "$BITSTAMP_CSV" --state "$BTC_STATE" --freeze-sha256 "$PIN"
python -c 'import research_road90_official_settlement as r; print(r.protocol_sha256())'
python -m research_road90_official_settlement --registry "$REGISTRY" --registry-sha256 "$REGISTRY_SHA" \
  --packet "$OFFICIAL_PACKET" --packet-sha256 "$PACKET_SHA" --out "$NEW_PRIVATE_REPORT"
```

For the official runner use a new eligibility registry with `official_settlement_90246` containing `protocol_sha256`, the verified `last_sample_offset_s`, and `comparators` with any `production` and `master` SHA-256 pins. The packet manifest has schema `road90-official-settlement/1`, exact registry digest, phase `prospective`, index `CF_BENCHMARKS_BRTI`, clock `actual_local_receipt`, row count and `settlements.jsonl` SHA-256. See the fixture for keys and field shapes. Freeze the official rule/grid and comparators before opening the assessment package. Existing learning runners require their respective finalized manifests and DONE markers. The guard holds sealed inputs until their own assessment windows mature.

The numerical Bitcoin run used NumPy 2.5.4. The **91 focused software tests passed** with the research dependencies installed. The report and reproducible data-specific counts are separate from those tests. No candidate reached an actual Kalshi release or Telegram authorization. [Results and learning dry tick](../research_artifacts/tournament/road90-90246-results.json)
