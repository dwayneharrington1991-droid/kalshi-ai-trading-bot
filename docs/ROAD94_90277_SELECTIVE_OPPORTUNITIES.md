# Road to 94 command 90277

## Results

A new development experiment compared a price-only direct model, a direct
model with archived volume, and a staged model with the same volume
features. Each staged forecast separates entry retention, target
attainment before downside, usable advance lead, and exit retention.
The classification target requires all four stages. The independent
timing estimate and downside diagnostics use the same features without
sharing their outputs with the classification fit.

The experiment used the already pinned Binance second archive from PR #44.
It used the first five days for dynamic peak targets, the next three for
risk fitting, and the next three as a development check. The four previously
held-back days stayed out. This is viewed development data with its own
new labels, with no new independent days or Kalshi market packets.
The spot entry proxy allows no more than one basis point of adverse entry
repricing. The exit proxy requires the move to persist to a later traded
second. Neither is executable contract evidence.

| 120-second development diagnostic | Price-only direct | Volume direct | Volume staged |
|---|---:|---:|---:|
| Brier on 7,702 matched resolved rows | 0.03144 | 0.03149 | 0.03173 |
| Warnings at the exploratory 5% score cut | 278 | 276 | 287 |
| Usable spot events caught | 4 | 4 | 11 |
| Unresolved warnings | 161 | 156 | 141 |
| Conservative precision | 1.44% | 1.45% | 3.83% |
| Recall of 106 observable actionable blocks | 3.77% | 3.77% | 10.38% |
| Coverage of 288 spot blocks | 96.53% | 95.83% | 99.65% |
| Median modeled usable lead on detections | 19 s | 15.5 s | 22 s |

These low-cut tables were added after observing development abstention;
they did not set a release threshold. The 120-second staged result had
135 observed wrong or late warnings and 141 unresolved. Its one-sided
binomial lower diagnostic was 2.16%. This relies on independent observations,
which repeated intraday spot blocks do not establish. Even crediting all
unresolved warnings gives a maximum of 52.96% for that cut. At 300 seconds,
the staged model caught six events at the exploratory 5% cut, versus ten
for the direct volume model. At 30 seconds, training support was insufficient
to fit the models. Fixed cuts from 50% to 99% produced zero warnings wherever
models fit. Their precision is undefined, with no qualification.

The conditional timing head worsened 120-second error from 21.42 s
for the fit median to 23.44 s with archived volume. Downside Brier was
0.24411 with volume and 0.24396 for the matched price-only comparator.
Neither result demonstrates a dependable incremental advantage. No
after-fee expectancy is estimable from this spot source.
[Aggregate spot development report](results/road94_90277_selective_spot.json)

## Kalshi local runner with distinct freeze and assessment phases

PR #41's validated quote and evidence formats remain the ingestion
contract. The new machine-readable descriptor references their paths
and hashes. Use the shared protected cohort inventory and the existing
December 17, 2026 18:00 UTC boundary. Use separately registered fit,
calibration and prospective windows. Record the earliest acceptable
boundaries from the data owner and avoid all existing studies.
[Descriptor JSON Schema](../research_artifacts/schemas/road94-selective-packet-v1.json)
[Underlying quote and market evidence requirements](ROAD94_90254_PRICE_PATH.md#kalshi-handoff-for-claude)

Each phase includes the existing `manifest.json`, `kalshi.jsonl.gz`
and `road94-kalshi-evidence/1` sidecar with digest binding. Use explicit
source-event and receipt clocks, real depth and prices for both sides,
effective fees and the official settlement record. The packet audit
checks the phase time, quote observation clocks, market identity, rule
and model digests. Quote gaps are retained. Quote gaps and suspect
reconnects cannot be repaired by borrowing data from a different market.
If including matched forecast records, retain original decision time,
availability cutoff, model and horizon. For a raw quote research phase
the forecast list may be empty.

Before registration put the following two keys in the existing registry's
`road94_selective` object:

- `protocol_sha256` from the command below.
- `slippage_fraction_per_fill` with the study's frozen per-fill adverse
  slippage assumption, in native price fraction units. Example 0.005 means
  half a percentage point, with no claim that this is the observed slippage.

The descriptor takes `registry`, `registry_sha256`, and `packets`.
Each phase entry takes `quotes`, `quotes_sha256`, `evidence`, and
`evidence_sha256`. Freeze needs fit and calibration entries. Assessment
needs a prospective entry and the original externally recorded freeze digest.
These descriptors may be separately pinned. Use absolute local paths.
Example local invocations:

```bash
export PYTHONPATH="$PWD:$PWD/scripts"
export SLEDGEHAMMER_OFFBOX_WORKER=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -c 'from research_road94_selective_kalshi import protocol_sha256; print(protocol_sha256())'
python -m research_road94_selective_kalshi freeze \
  --config "$FIT_CONFIG" --config-sha256 "$FIT_CONFIG_SHA" --out "$FROZEN"
python -m research_road94_selective_kalshi assess \
  --config "$PROSPECTIVE_CONFIG" --config-sha256 "$PROSPECTIVE_CONFIG_SHA" \
  --freeze "$FROZEN" --freeze-sha256 "$FROZEN_SHA" --out "$NEW_REPORT"
```

The runner requires fit and calibration to finish before the prospective
window begins, and requires the prospective phase to mature before
assessment access. Record the printed freeze digest independently before
the prospective opening. The descriptor contains local paths which should
stay private. The freeze contains portable JSON coefficients, both input
phase digests and calibration results, with no executable model
serialization. Output creation is exclusive. Scope is research-only.

The price target is learned on the earlier fit markets. A separate group
fits the action heads. The first half of calibration is for mapping scores
to probabilities. A later calibration group chooses the first permitted
cut meeting the lower-bound and sample filters. Insufficient calibration
support means no eligible cut. Candidates use action coverage and recall
with at most one earliest warning per market and a frozen, multiple-cut
adjustment. The gate requires at least 100 warning markets, at least five
UTC days and a one-sided conservative lower bound of 94%. Serial
dependence still needs independent review. A passed software gate does
not authorize alert delivery or model promotion.

The prospective replay reports 30, 60, 120, 180 and 300 seconds where
supported and 3/5/10/15-second manual reaction scenarios. Fee and
slippage estimates are explicitly quote-based and scored on resolvable
attempts. Missing outcomes remain in the warning denominator. Compare
the same candidates across quote, richer direct, and staged models.
No automatic order path or network delivery is included.

## Spot reproducibility and outstanding validation

Use the same off-box environment and pinned archive as PR #44.

```bash
python -m research_road94_selective_spot --archive "$BTC_ZIP" --out "$NEW_SPOT_REPORT"
```

Report SHA-256
`7db3307dc8b70f14759a9e23d3c527df1d253c9ca956785dc169891bfe0da60d`.

No eligible private file or pinned packet was visible here. The runner
has local software-test coverage. Real Kalshi target attainment,
post-delay expectancy, and independent precision remain unmeasured.
Existing FLIP, BUY, SELL, FIRST 6 MIN, MINUTE-6 FINAL, FINAL 5 MIN,
FINAL 1 MIN, MASTER and Engine A–K studies keep their prior definitions.
