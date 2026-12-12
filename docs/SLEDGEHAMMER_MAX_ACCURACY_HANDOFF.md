# SLEDGEHAMMER independent research checkpoint — 2026-12-11

## Evidence and coordination matrix

These are the latest published, comparable results recovered in this checkout. A suggested pairing is a hypothesis. A dash marks an unmeasured or unverified finding. The record sources are [Claude's status](SLEDGEHAMMER1_STATUS.md), [the Codex research log](SLEDGEHAMMER1_CODEX_HANDOFF.md), [Copilot's checks](SLEDGEHAMMER1_COPILOT_HANDOFF.md), and [FIRST 6 MIN](first6-accuracy-recovery.md).

| Engine | Strongest evidence and time scale | Weakness, economics and independent contribution | Status and next matched test |
|---|---|---|---|
| A · Chart | CHART2 had 60–66% developmental directional accuracy at about 33% coverage. Its best tested Brier was 0.239 at 300 s. | Early live-shadow slice averaged −4.5¢ per signal across 21. Independent after-cost uplift remains unverified. | Frozen shadow. Compare the same longer-horizon markets with E and separately add B. |
| B · Depth and executed pressure | Separate displayed depth and executed pressure; tested toxicity, imbalance and CVD. | Depth classifier near 51%. XEX-TOX −3.6¢ across 91 opportunities, interval about −10¢ to +2.3¢. Only 2 of 19 decisions in a later check had both exchange flow windows. | Collecting and research. Pair with I only on receipt-complete rows; track missing coverage separately. |
| C · Order-book neural networks | DeepLOB-lite, TLOB-lite, LiT-lite, LOBERT-lite, causal TCN, gated GRU and causal attention have research paths. Best horizon/regime and genuine relative skill remain unverified. | No comparable genuine neural results or completed resource-fit training receipt in this checkout. | Latest published desktop probe left the optional Engine C job memory-constrained. Compare existing models with depth/momentum controls when data and resources qualify. |
| D · Time series | Chronos-Bolt tiny 300 s direction 53.1% vs 61.7% momentum over 574 calls. Chronos/TimesFM showed no Brier advantage in the reported research. | Market momentum was stronger in that comparison. After-cost improvement unverified. | Research. Require price-only and momentum controls before adding any D output to MASTER. |
| E · Executable price | Anchored 120 s bid MAE 12.51¢ vs 13.23¢ persistence, 347 overlapping forecast rows across just 13 exploratory markets. Paired improvement 0.24–1.14¢; nominal 80% interval covered 78.4%. | Dollar-value edge unverified. Six older model comparisons had no validated winner; at 5 s the time-only baseline Brier was 0.2238 vs 0.2355 for the best challenger on the small assessed sample. | Strongest numerical bid-forecast lead. Replicate privately with persistence, market momentum and fees; add J only on common entries. |
| F · Derivatives and regimes | Earlier regimes yielded about 61–62% directional accuracy in selected research. Relative strength by horizon unverified. | Net negative at 5 s. No mature derivatives ablation demonstrated independent value. | Research. Test volatility or regime interactions with E one at a time. |
| G · Calibration | Calibration and reliability tooling; E's 120 s intervals are a measured example. | Interval coverage is conditional on retained observed outcomes. Calibration alone does not create an edge. | Scoring tooling. Compare market-clustered interval coverage and reliability by regime and available input family. |
| H · Settlement | Opening AI #1 official historical record 448/829 (54.0%, Wilson 50.6–57.4%). MINUTE-6 FINAL published 111/125 (88.8%, seven days). | Settlement accuracy has a different target from scalp profitability. The original opening model has the weaker historical record. | Frozen live model reported; no independent live access in this session. Keep H outputs separate by lock time and target. |
| I · Cross-exchange | Measured lead-lag signal was concentrated near 1–2 s. | Lead dissipated by 3 s; no actionable independent contribution demonstrated at manual delays. | Collection and research. Test B/I only with documented two-venue continuity. |
| J · Anticipation, reversal and exits | Paired 20–40¢ deterioration comparison improved mean per opportunity from −2.92¢ to −0.62¢ across 13. | Improvement interval crossed zero (−2.91¢ to +6.87¢). Later 15 s confirmation worsened results; no independently established large-loss reduction. | Research. Replicate with E on identical entries and recompute verified missed winners and delayed exit prices. |
| K · Last-minute reversal | FLIP-K2 validation Brier 0.0606 vs 0.0601 for Kalshi mid. Market price also beat FLIP-G on calibration. | No incremental predictive value or executable after-fee gain. | Shadow. Retain Kalshi as the primary comparator; test receipt-valid B/I only on a new sample. |
| MASTER | v0 genuine exploratory fit/calibration/validation market counts 34/6/6. Validation settlement log loss 0.314 vs 0.204 market; target-hit log loss 0.587 vs 0.594 market-only as reported by the historical research, with its small sample. | Negative exploratory economics, roughly −9.5¢/trade; no verified prospective lift, or established useful coordination. | v0 frozen shadow. v1 is a separate registered exercise. The development benchmark below tests useful marginal contribution without fitting on the reserved v1 cohort. |

The December 5 02:31 UTC settlement audit reported COMBINED CALL 25/47 (53.2%) in 24 h and 123/238 (51.7%) in seven days. MINUTE-6 FINAL had 35/36 (97.2%) in 48 h and 111/125 (88.8%) in seven days. FINAL 5 MIN had 61/67 (91.0%) in 24 h and 337/404 (83.4%) in seven days. The same-time Kalshi favorite comparison provides no demonstrated incremental improvement. AI #2 v4 research had 118/210 (56.2%); the v4 gate failed. FIRST 6 MIN remained WAIT/TESTING, with no verified directional skill. Neither directional settlement score serves as a profitable scalp count.

The 94-trade paper sample had 70.2% profitable, 59.6% target hits, mean win +13.4¢, mean loss −39.2¢, −2.24¢ net per trade, and $2.78 maximum drawdown. Holding the average payoff sizes fixed would require about 74.5% profitable trades merely to break even. Its profitable fraction was 14.8 percentage points below 85%, before uncertainty and coverage requirements. This is a historical sample. The current r3 result and the incremental effect of model coordination are unmeasured here.

## Exact research entry points

Use Python with NumPy and scikit-learn (local verification used 1.5.2, single-threaded BLAS/OpenMP). Run from this checked-out repository on independent compute. Every command below targets a privately transferred copy. The benchmark emits JSON to stdout and has no production interface.

Compute the digest before establishing a new development registry:

```bash
PYTHONPATH="$PWD:$PWD/scripts" python -c 'from research_master_coordination import protocol_sha256; print(protocol_sha256())'
```

The separate `sledgehammer-cohort.v1` registry must declare exact whole-market fit, calibration and unopened prospective windows, its freeze time, the shared protected-window inventory, and `master_coordination` with `protocol_sha256`, producer `versions` by engine letter, `quote_clock`, and `delay` (3, 5, 10 or 15 s). The registry must exclude any newer protected exercise as well. Supply two `master-v1-export.v1` packets with the registry SHA, phase, `expected_net_120` head, contract and decision identity, order-book bid/ask and sizes, quote clocks, immutable engine predictions with versions and receipt timestamps, and executable outcomes with their known-at timestamps. The label is per contract with fees; verify arrival window and price cap with the existing label generator. Run each delay with its own bound packet declaration; do not merge rows across delays.

```bash
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 PYTHONPATH="$PWD:$PWD/scripts" \
python scripts/research_master_coordination.py \
  --registry "$REGISTRY" --registry-sha256 "$REGISTRY_SHA256" \
  --fit "$FIT_PACKET" --fit-sha256 "$FIT_SHA256" \
  --calibration "$ASSESSMENT_PACKET" --calibration-sha256 "$ASSESSMENT_SHA256"
```

The assessor compares price-only, one engine plus price, equal weighting, existing MASTER methodology, the purged out-of-fold stack, its spread interactions, and leave-one-out versions on identical rows. It reports single-engine forecast residual correlations, qualification disagreement, forecast error versus price-only, coverage, score-level mean calibration, and conservative expected-net results. The 0/1/3¢ selection comparisons and five price bands are fixed. The reports are exploratory; correlated rows are clustered by market and comparisons are not promotion tests. Treat high residual correlation as a reason to investigate redundancy on a fresh cohort. Expect at least 30 observed assessment markets and 30 usable out-of-fold fit markets; more are needed for useful narrow-band intervals.

The exit replay uses the same decision and delayed entry for fixed-time, fixed +3¢ target, target-with-stop and target-with-deterioration rules. It accepts a checksum-pinned calibration archive with no settlement outcomes, records separate cells at 60/120/180/240/300 seconds and 3/5/10/15 seconds across the five entry bands, and measures persistence error against an independently received bid after the same manual delay. It reports both the observed matched net difference and each policy's conservative absolute results; missing fills and missing exit quotes retain their own counts. Put the output of `PYTHONPATH="$PWD:$PWD/scripts" python -c 'from research_matched_exit_horizons import protocol_sha256; print(protocol_sha256())'` in the new registry's `matched_exit_horizons_sha256` field before evaluating.

```bash
PYTHONPATH="$PWD:$PWD/scripts" python scripts/research_matched_exit_horizons.py \
  --registry "$REGISTRY" --registry-sha256 "$REGISTRY_SHA256" \
  --calibration "$QUOTE_BUNDLE" --manifest-sha256 "$QUOTE_MANIFEST_SHA256"
```

For mature BIDSHADOW-1 choose the existing bounded recorder snapshot from install `8281563cad54daa69b464dcbb6299ff8873b93f2`. Acquire it via an approved private path, separate from BIDSHADOW-2. Bind it with a private JSON receipt carrying `schema: bidshadow1-private-snapshot.v1`, `installed_commit`, `installed_at` (Unix seconds), `captured_at` (Unix seconds), `artifact_sha256`, `bytes` and `sha256`. Independently verify the receipt checksum and original installation record. Never upload raw tapes or receipts to GitHub.

```bash
PYTHONPATH="$PWD:$PWD/scripts" python scripts/research_bidshadow1_evaluate.py \
  --snapshot "$BIDSHADOW1_SNAPSHOT" --receipt "$BIDSHADOW1_RECEIPT" \
  --receipt-sha256 "$BIDSHADOW1_RECEIPT_SHA256"
```

This scores first predictions per market/side/30-second bucket against their paired recorded executable bid. The original log lacks independently verifiable exit receipt timestamps, so the result alone cannot establish execution correctness or profitability. Keep BIDSHADOW-2’s separate durable recorder and evaluation workflow in [PR #18](https://github.com/dwayneharrington1991-droid/kalshi-ai-trading-bot/pull/18). It opens December 12 00:00 UTC and closes December 14 00:00 UTC. MASTER v0 also needs a private frozen recorder snapshot, model identity and independently verified settlement and quote outcomes.

## Operational checkpoint and handoff

- Claude's last published desktop probe reported fit transfer verified 9/9, 11.9 GB free storage, 2.2 GB available RAM and 4.7 GB commit headroom. The optional Engine C estimate was about 3.5 GB available RAM. This predates the owner-reported restart. Live recovery, current job completion, separate calibration receipts and eight model artifact receipts are pending direct authorized evidence.
- The authority for r3 is the pinned registry and its 29 matching source fingerprints at the registered research checkout. Its prospective end is December 11 14:00 UTC / 07:00 MST. Preserve the six-hour pre-prospective freeze. The new tools are separate from that registry, its outputs, and Claude's resource recovery. Keep all r3 outcomes and artifacts on the approved procedures.
- Have Copilot independently check sentinels for fresh quotes, stable market/decision IDs, both exchange receipt windows, completely missing vs verified zero flow, per-side fees, and net labels at each of the four delays. Have Claude transfer only the approved source tapes and digest receipts. Freeze any newly authorized independent prospective study before selection using its outcomes, and keep experimental BUY delivery paused.
- Research only. No production integration is needed for these tools. Preserve model `b50b9dc30f6d664c`, threshold 0.55, existing risk controls, and manual-only signals.
