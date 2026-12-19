# Operation FLIP specialist research

## V0 matched-spike comparison

The 74.33%, 83.55%, and 83.99% published V0 scores describe fades in
an ask that had already spiked. PR #48 recovers the count arithmetic.
The original ledger and source tape were unavailable. This experiment
asks whether V0's second-book condition adds value among comparable
spikes using the two pinned, previously examined four-hour Polymarket
development books. It uses a disjoint historical cohort from any Kalshi
prospective study and cannot estimate Kalshi trading performance.

A control also has at least a one-percentage-point rise in its own ask,
with the opposite ask rising by at least half a point. A match must
share market, side, half-hour stage, and both ask-price bands.
Matching also bounds differences in spike size, spreads, and recent
bid momentum for both sides. Each control snapshot is used once and
separated by more than the maximum diagnostic horizon from its case.
Neither future observations nor matched outcomes enter the matcher.
The table uses a two-point diagnostic threshold solely for comparison
with the historical label. Freeze and replay use independent dynamic
targets.

Only four of 472 V0 triggers found controls, all in one market. At
each of 10, 15, and 20 seconds, two pairs lacked complete corresponding
quotes. Of the two resolved pairs, neither strategy showed an
opposite-side bid two points above its own starting ask. One matched
control showed a same-side ask fade for which the V0 case did not.
There is insufficient matched support to estimate conditional
advantage. No comparative confidence interval is meaningful with
one market. The prior public replays stay exploratory.
[Machine-readable results](results/road94_90284_matched_spikes.json)

## Specialist candidates for verified Kalshi packets

Each family uses the same pinned, independently generated target and
the same operational label from PR #48. A conservative training and
calibration label counts unresolved observations as misses, and both
phases require at least five markets with resolved positives and five
with resolved negatives. Weighting gives each market equal total weight.
Calibration uses a separate chronological window. An output outside
its calibrated score range abstains. Each family uses only features
available within its cutoff.

| Research lane | Additional information |
|---|---|
| quote_momentum | Current ask and spread, time remaining, distance to target, recent bid momentum on both sides |
| two_book_spike | Both ask changes, opposite ask and spread, and a V0-style threshold interaction |
| queue_specialist | Displayed imbalance and queue additions and removals at unchanged prices |
| low_price_late | The queue feature set with independent fitting inside asks of 10% or less and the final 120 seconds |

Observed queue changes can reflect cancels, additions or fills.
Independent trades and exchange receipt clocks are needed to test
absorption and BTC leadership. Select a horizon that still fits before
close. A 30- or 60-second target leaves opportunities for the final
two-minute specialist. The roster reports the final 60 seconds,
the preceding minute, earlier stages, all recorded price bands, both
sides, and usable lead at 5/10/15/20/30/45/60/120 seconds across
3/5/10/15-second manual reactions with two seconds modeled for
processing. Actual Telegram latency, separate onset and time-to-target
forecast skill, independent BTC and neural signal contributions, and
realized execution require data that were unavailable. No current
candidate has qualified for delivery.

## Local integration and verification

Use the established PR #46 fit and calibration descriptors and PR #48
model-tied ledger format. Register a **new** fit, calibration, and
prospective cohort with the full protected-window inventory. Previously
registered runs retain their original code revision and protocol
fingerprint. This branch extends the existing roster evaluator.
It does not migrate prior manifests.

In the new registry, set both protocol fingerprints from the commands
below. Register matching `horizon_s` and `slippage_fraction_per_fill`
in `road94_flip_intelligence` and `road94_flip_roster`. Use
`KXBTC15M_EXECUTABLE_PRE_ONSET_APPRECIATION` as the roster target.
Set `target_protocol_sha256` to the existing PR #46 target protocol
fingerprint. List the intended engine and specialist slots by name in
`road94_flip_roster.planned_models`. After fit and calibration mature,
generate the existing PR #46 target freeze and then run:

```bash
export PYTHONPATH="$PWD:$PWD/scripts"
export SLEDGEHAMMER_OFFBOX_WORKER=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -c 'from research_road94_flip_intelligence import protocol_sha256; print(protocol_sha256())'
python -c 'from research_road94_flip_roster import protocol_sha256; print(protocol_sha256())'
python -m research_road94_flip_intelligence \
  --config "$CONFIG" --config-sha256 "$CONFIG_SHA" \
  --target-freeze "$TARGET_FREEZE" --target-freeze-sha256 "$TARGET_FREEZE_SHA" \
  --out "$NEW_SPECIALISTS"
```

Record the specialist digest and frozen model IDs in an immutable
`road94-flip-model-roster/1` manifest before prospective opening.
Required fields are `schema`, `registry_sha256`, `target_freeze_sha256`,
`frozen_at` (UTC epoch seconds), and `models` (every planned lane mapped
to its artifact digest). Multiple paths through one specialist artifact
share its digest and retain separate lane names. Save the manifest
digest in an independent pre-window checkpoint. The separately pinned
manifest avoids a circular dependency between the original registry
digest and the hashes of models produced against that registry.
A family omitted from the fitted artifact has no forecasts to record.

Load once with `load_model(path, digest, registry_sha256, target_freeze_sha256)`.
Use `ledger_row` with the actual frozen family name, exact PR #48 sample
identity, ordered quote tape and parallel observation times, and actual
cutoff, emission, and availability times. Keep these rows in the
existing externally sealed shadow recorder. The helper computes no
future-derived quantity and cannot send any alert. Score only after
prospective maturity with the same PR #48 evaluator:

```bash
python -m research_road94_flip_roster \
  --config "$CONFIG" --config-sha256 "$CONFIG_SHA" \
  --freeze "$TARGET_FREEZE" --freeze-sha256 "$TARGET_FREEZE_SHA" \
  --model-roster "$MODEL_ROSTER" --model-roster-sha256 "$MODEL_ROSTER_SHA" \
  --ledger "$LEDGER_DIR" --ledger-sha256 "$LEDGER_MANIFEST_SHA" --out "$REPORT"
```

Compare on matched rows, then check per-lane coverage and unresolved counts.
A separate development generation can train from subsequently eligible
scored windows after independent evaluation is complete. Keep any
assessed window out of the next generation's independent test. Model
refreshes require a new freeze and never alter production or prior ledgers.
