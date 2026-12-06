# Joint temporal bid and executable exit study checkpoint

The base desktop PR #15 preserved Claude's storage recovery and both export-integrity regressions. Its earlier `9e45533` exact SHA passed hosted CI. The conflict resolution is `cf04cd5`; the neural and tail studies are isolated in a stacked branch. This study does not replace the r3 trainer, scheduler, model, thresholds, artifacts, sealed studies or production. No private approved market tapes were present for this work.

## Joint quote-sequence experiment

`research_joint_temporal.py` compares two compact encoders (causal TCN and gated GRU) with bid persistence, same-time midpoint and empirical price/spread-conditional bid changes. Both directions are scored independently at each fixed 30-second decision. Each seven-step feature sequence covers 60 seconds and carries a missing-frame flag. The model jointly predicts ordered numeric 10/50/90% bid quantiles at 60, 120, 180 and 300 seconds. Labels require independently received, size-qualified arrival quotes after the registered 3/5/10/15-second reaction delay, an entry no worse than the recorded ask, and a horizon measured from that entry plus exit delay. No exit at or beyond market expiry is accepted. Price forecasts use the preferred 20–65¢ entry band. Price accuracy is separate from profitable calls.

Train only in approved fit, calibrate on the separate calibration phase, and pad joint intervals using one maximum error per market. A broad interval may be calibrated on observed rows and still impractical. Prospective reports include observation counts, paired market-clustered MAE differences, interval width and coverage, and market counts with missing or expired observations. Calibration concerns across regimes and dependent markets remain. Overlapping decisions are research comparisons and must not be compounded into a portfolio or counted as statistically independent.

To use this with private phase exports, adopt a separate pre-data registry, list every protected/previously reused interval and bind `joint_temporal_bid` to the exact `protocol_sha256`, one `architecture`, and one `delay`. Pin the transitive dependency closure, exact repo revision and per-phase quote manifest SHA. `research_joint_temporal.py freeze --help` and `evaluate --help` expose the commands. Use the existing detached off-box study mechanism, not the already-installed r3 task. The frozen artifact is checksummed numeric NPZ and requires no pickle. Nonfinite masked outcomes never contribute a loss gradient. Records do not serve as a live execution or Telegram strategy. The new model deliberately starts with causal quote and displayed-depth inputs; genuine executed pressure, venue alignment, derivatives and sequence-depth inputs require separately verified source bundles for ablations.

Same-worker synthetic microbenchmark (2,400 rows, 100 market IDs, 7 × 6 input; alternating candidate process; one thread, eight epochs). Generate float32 sequences with `default_rng(268).uniform(.1,.9,(2400,7,6))`, then label four price horizons as last-input bid plus Gaussian noise clipped to [0,1]. Process high-water RSS from Linux `resource.getrusage` includes PyTorch:

| Architecture | Parameters | Train seconds | 2,400 forecast seconds | Peak RSS |
|---|---:|---:|---:|---:|
| Causal TCN | 1,664 | 1.622 | 0.007 | 329,676 KiB |
| Gated GRU | 1,728 | 1.466 | 0.011 | 318,704 KiB |

This verifies small candidate resource use, not Windows behavior, full Engine C resource requirements, or predictive performance.

## Liquidity confirmation experiment

`research_liquidity_tail.py` tests a distinct candidate: confirm a pre-existing net deterioration trigger only when displayed bid size fell by at least half and the spread widened by at least two cents over a causal ten-second comparison. Separate passive book changes from actual executed activity. Both arms use the same registered opportunities, +3¢ target, delayed executable entry/exit rules, and fee basis. Report after-fee loss size, ten-cent tail losses, conservative mean net, unknown paths and paired whole-market uncertainty for 3, 5, 10 and 15 seconds. An unobserved entry or exit keeps a conservative downside bound. A missed entry never counts as profitable. The new hypothesis could delay useful exits as well as filter noise; its outcome was not seen during design.

Set `liquidity_tail_protocol_sha256` from the exact module in an independently adopted registry. `research_liquidity_tail.py --help` takes only a mature prospective export and exact manifest. Keep this run out of r3 and BIDSHADOW and do not use any protected market outcomes for selection. No proposed changes to live exit logic.

## Continuation and readiness

Latest proven numbered work packages are tracked in PR #15, the streamed Engine C resource sprint, and this stacked study. Prior tests for compact depth models, executed-pressure coverage, XEX input alignment and MASTER receipt packets still apply. The new temporal pipeline extends E (executable bid forecast) and G (uncertainty); the new passive-liquidity hypothesis extends E/J. Engines A/B/C/D/F/H/I/K and MASTER retain their earlier distinct readiness; none received a newly validated live model here. Critical readiness evidence still missing includes a genuine approved tape for both experiments, independent commissioning of live BIDSHADOW-2, authorized 8768 build-matched CPU profiling, approved private depth/flow packages and subsequent same-window comparisons. The lack of those sources is independent of the success of software tests. Do not infer a revised win rate or positive after-fee expectancy from synthetic data.
