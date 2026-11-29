# Opening settlement sequence study

This offline candidate starts from Claude's PR #4 head `e72b77822bb3e1035488ede9c52c0f786374bb2b`. That revision contains IND1, CAND2 (CAL1 and GBX1), OF3, FX1 and MK1. Its shadow lock records probabilities before settlement. A before-settlement lock does not on its own establish that every input was available at opening, so the new benchmark requires an opening-eligible record. No deployment or model artifact is part of this change.

The Phase 5 readiness regression now validates the separately added withdrawal shadow fields before comparing the rest of the opening record exactly against the approved base. This preserves the existing test for changes to live features, probability, direction and receipts.

Claude's later PR #4 report at `075e406e1515189835126cae0392d75bef787a4c` touches the scheduled runner, its report and its tests. Those files are disjoint from this branch. Keep its before-settlement shadow-lock results separate from the benchmark for calls actually available at opening. The supplied handoff reports around 150 non-reserved markets with one-second data. That would fall short of this study's combined 160-observation minimum even before timestamp, label and class-balance checks.

On that exact report revision, a synthetic `outcomes7` row with an UP settlement and an in-window lock with AI #1 P(UP) 0.51 and IND1 P(UP) NaN produced an IND1 sample count of one and a NaN Brier score. Require finite numeric probabilities in [0, 1] before constructing the paired sample. The same report currently emits no Kalshi-mid benchmark despite describing one. Keep benchmark coverage explicit and use original, timestamp-audited quotes when adding it.

## Fixed candidates

- **Momentum control.** L2 logistic on five returns, realized volatility and recent directional persistence.
- **Causal filters.** A fixed bank of trailing mean and acceleration filters on one-second returns, summarized in six chronological blocks. An L2 readout tests whether temporal shape contributes beyond the momentum control. The kernels are fixed. This is a small causal convolutional candidate and does not train a deep CNN, recurrent network or attention layers.
- **Trajectory neighbors.** A different model family with no fitted parametric weights. It compares six volatility-normalized BTC path points with the nearest 15 training paths. Scaling uses training rows only.
- **Fixed average and consensus.** Equal-weight average of filters and neighbors, plus an independent decision policy that requires both calibrated members to clear 55% in the same direction. The report measures disagreement, which model wins disagreements, and error correlation. It also compares both ensemble policies against their individual components on the same opportunities.
- **Cross-asset ablation.** The BTC filter model is refitted on the same completely observed BTC, ETH and SOL cohort as its challenger. The challenger adds matched relative returns at 5, 30 and 120 seconds and relative volatility. Eligible book or order-flow models can be compared using the separate benchmarks. Untimestamped depth, wall disappearance and inferred absorption are outside this experiment.

Each second uses its own exchange-event and collector-receipt cutoff, starting 180 seconds before the opening and ending one second before it. An observation must be at most two seconds old for that point. Missing runs are left missing. The readout is fitted once, then calibrated on a distinct chronological block. Labels observed at or after a fit or calibration boundary are unavailable for that stage. A nonpositive calibration slope falls back to the calibration base rate.

The earliest useful comparison is incremental Brier score against momentum and the fit-time base rate on identical unseen openings, then matched comparisons against timestamp-audited AI #1, AI #2, COMBINED, IND1 and GBX1. Kalshi P(UP) is a benchmark only. The report gives accuracy, counts, coverage, Brier, AUC, log loss, calibration and Wilson intervals. Paired Brier uncertainty uses whole UTC-day blocks and is withheld below five distinct test days. That minimum governs reporting, not promotion.

## Private registration and input

Register a **new** `opening-sequence-v1` spec before capture. Supply timezone-aware `registered_at`, `starts_at`, `calibrate_at`, `test_at` and `ends_at`. The four window boundaries must align to quarter-hours. The `protected` object maps each of V1–V5, OF1–OF3, IND1, CAND2, FX1, FX2 and MK1, and any later reserved studies, to a complete list of `{market_id, opens_at}` objects. Obtain the exclusions from trusted study inventories. This code checks collisions but cannot authenticate the operator's inventory or registration.

Supply one JSONL row per non-reserved quarter-hour. Each row identifies the market, `opens_at`, target `opening_final`, official UP/DOWN `label`, `label_origin: "official_kalshi"`, `label_observed_at`, and `coinbase_spot` with venue `coinbase`, product `BTC-USD` and `ticks`. Each tick has an immutable `event_id`, USD `price`, `event_at` and `received_at`. To record an unscorable opportunity, supply `label: null` and `missing_label_reason` of `NO_LISTING`, `UNSETTLED`, `UNVERIFIED` or `CONFLICTING`. Include these rows even when no model can be scored.

Optional `cross_assets.ETH` and `cross_assets.SOL` are the corresponding `coinbase` spot streams for `ETH-USD` and `SOL-USD`. Optional `benchmarks` entries are keyed by `AI1`, `AI2`, `COMBINED`, `IND1`, `GBX1` and `KALSHI`. Each needs `latest_input_at`, `locked_at` and `p_up`. Model benchmarks also require their recorded `call` and `model_version`. Quote probabilities are never read by the models. This study estimates no economic edge. That requires separate executable asks, displayed size and a pinned fee and slippage schedule.

```sh
OPENBLAS_NUM_THREADS=1 python scripts/research_opening_sequence.py \
  --records /private/opening-sequence.jsonl --records-sha256 VERIFIED_DATA_SHA256 \
  --spec /private/opening-sequence-registration.json --spec-sha256 VERIFIED_SPEC_SHA256 \
  --out /private/opening-sequence-report.json
```

Dependencies are existing Python and NumPy. Source rows are read sequentially and only small feature vectors are retained for fit and assessment. Keep raw captures, labels and authenticated hashes in the private handoff. The first useful run needs at least 100 fit, 30 calibration and 30 assessment observations with both classes in every block. A valid candidate needs a separate prospective test even if those development counts are met. Reversal risk is a separate hypothesis. Measure a strike-side change using a verified path during the outcome window, with the reference and label defined before collecting it. A final settlement alone cannot label an intramarket reversal.

## External methods reviewed

| Repository at inspected revision | License observed | Research lead |
| --- | --- | --- |
| [GRDazzle](https://github.com/GRDazzle/BTC-15-Minute-Trading-Bot/tree/3b025feeb92fb235287c11d31333fd66a9263b76) | No license file found | 180-second convolution/recurrent architecture and a chronological market-group split. Its generator samples checkpoints after minute five and substitutes Coinbase direction when a Kalshi outcome is missing. Those reported results cannot establish opening-to-official-settlement accuracy. |
| [BJW333](https://github.com/BJW333/BTC_15Min_Trading/tree/158da0d55b5746789163cf2e027a75d8620ce8ef) | MIT | Relative ETH/SOL momentum as a separately scored ablation. Its one-minute LSTM is a different clock and data contract. |
| [reedjacobp](https://github.com/reedjacobp/kalshi-trading-bot/tree/217355f3babe0f6a764a360f9b759dbb7bd38594) | No license file found | Signal consensus and cost sensitivity. Late-market strategies address a separate decision time. |
| [corbanCodes](https://github.com/corbanCodes/btc-15minute-dashboard/tree/05877ca4dd6760a9745c9deacc42fb94476f56c0) | No license file found | Separate fees from high hit rates and preregister comparisons before sweeping parameters. |
| [jaldrich2023](https://github.com/jaldrich2023/KalshiBot/tree/6f173410ed035e84761163efa1d584cf8191988b) | MIT | Volatility-normalized reference distance and calibrated risk that the side ahead loses. Define the target precisely before comparing it with intramarket reversal. |
| [Charlesganu2004](https://github.com/Charlesganu2004/kalshi-15m-backtester/tree/ad8b0023b62ac6a3e08067ec78b4e41861eee2ef) | MIT | Executable-price and fee sensitivity. A retrospective paper fill does not establish a tradeable edge. |

The implementation was written independently for this repository. No verified source for Ashenbot, DegenHedge or SpectralEdge was present in the checked repository. Their reported methods and performance were excluded.
