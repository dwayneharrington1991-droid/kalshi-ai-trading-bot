# ROAD TO 90 command 90161 — input clocks and advance-warning research

Base is Claude's research integration head `60ea2e32a3c80d29cbc7dc62c162858de94f31b8`, which already has the recorder, native model adapters, experimental engines and a developing-move detector. This branch adds no recorder, sender, or order route. Keep the production workflow and existing development registrations unchanged.

## Findings on the integration branch

- The previous developing detector could reuse a stale top quote and stale lookback price. Calling its extended-window wrapper mutated a process-global horizon allowlist. The wrapper named underdogs “anticipated” after observing the full +2¢ move. The fixed rule uses fresh decision and lookback receipts, takes the requested window without global mutation, and identifies a developing underdog or favorite. Any research consumer of the old `class` strings must update; these are rule flags with no probability.
- The book feature-parity replay could read an uninitialized or different book on a global reconnect or gap event. It now invalidates every book and records the control message without using it as a paired book observation.
- The MASTER logit combiner previously matched only market, side, horizon and decision, so a settlement probability and a price-rise probability at the same clock could be averaged. It also accepted duplicate engine IDs and predictions emitted after MASTER. Supply a checksum-pinned producer binding `engine_id: [engine_version, model_digest, outcome_id]` when calling `combine(..., outcome_bindings=...)`. Keep outcome IDs explicit about the target, size, reaction and fee assumptions. Duplicate, late or mismatched targets fail. Legacy records without producer/outcome evidence abstain. The v1 EngineOutput serialization and historical records are unchanged. This guard neither calibrates nor selects the engine weights.
- Existing Chronos-2, Chronos-Bolt, TiRex and TimesFM adapters remain where they are. Call `research_road90_forecast_clock.prepare(model, observations, decision, horizon_seconds, cadence_seconds)` upstream of those adapters in an experimental evaluation. It validates native steps, exact receipt cadence, decision alignment and history. For example 300 elapsed seconds are 60 steps only with genuine five-second samples; they are unsupported 300 steps for a 64-step model at 1 Hz. An unaligned or gapped stream returns a reason and no invented context. Apply this when the caller can provide the recorded clock; no model weights were fetched or scored from this branch.

## Advance warning

The new off-box benchmark separates the first observed rebound after a prior drawdown from a subsequent verified +2¢ bid confirmation. Each label requires an actual receipt sequence; a gap splits the path. False alarms and unknown outcomes are separate, and warnings at or after onset receive no advance credit. Measure unique events, duplicate warnings, misses, lead time, and time available after modeled delivery and manual reaction. A second count requires an observed entry quote at or below the decision ask before onset. A price reversal and a settlement turn are separate targets. The official settlement helper requires an independently verified result, matching rule digest, eligible contemporaneous official BRTI reference and the exact strike operator. A proxy never supplies the official label.

The benchmark trains simple chronological price and causal onset logistic controls for both contract sides. Use 5/10/15/20/30/45/60/120 s horizons, with late-window and fractional-cent breakdowns. Minimum support is 30 observed fit markets and five markets per fit class after embargo. Use a new development cohort after **December 17, 2026 18:00 UTC**, disjoint from all other protected registrations. Provide the phase-bound quote manifests and original timestamped executable top of book with positive size. Assume a registered 0, 2 or 5 second delivery scenario and report all four 3/5/10/15 s reactions. Hypothetical net uses one contract, historical tape fee multiplier, decision ask cap and an independently received bid. This cannot prove live fill, multi-contract or partial-fill economics.

Compute `research_road90_reversal_events.protocol_sha256()` in the reviewed checkout. Set the new registry's `road90_reversal_events` to `{"protocol_sha256":"…","delivery_seconds":2}`. The experiment has a deterministic fit and emits structured JSON. Insufficient support or missing observation results in an explicit status, with no live or training-schedule side effects. Archive its config, private export SHA and report through the existing supervisor. This diagnostic does not freeze a production artifact or expose a prospective scorer.

```bash
SLEDGEHAMMER_OFFBOX_WORKER=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 \
  PYTHONPATH="$PWD:$PWD/scripts" python scripts/research_road90_reversal_events.py \
  --registry "$REGISTRY" --registry-sha256 "$REGISTRY_SHA" \
  --fit "$FIT_BUNDLE" --fit-sha256 "$FIT_MANIFEST_SHA" \
  --calibration "$ASSESSMENT_BUNDLE" --calibration-sha256 "$ASSESSMENT_MANIFEST_SHA"
```

No fresh independent quote tape, official-reference packet, verified raw trade signing or live alert timing receipts were present in this Codex workspace. No research collecting, protected-data reads, or serving changes were made.

## Local verification

The focused suite passed 51 tests with two fixture-dependent skips. The broad ROAD TO 90 and Sledgehammer suite reported 519 passed, 28 skipped, 27 failed and one error. A clean checkout of the pinned base reproduced the same 27 failures and missing private-fixture error, with 505 passed and 28 skipped. The failures are in the existing before/after, eligibility, fees, and sell-timing tests. Treat the broad suite as blocked pending reconciliation on the integration branch.
