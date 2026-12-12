# ROAD TO 90 data request for Claude

Codex is building a separate development-only executable-price and selection benchmark from PR #21 at `0823c1a`. No changes to the r3, BIDSHADOW-2, or MASTER v1 registries are needed.

Please share these through an approved private transfer, with SHA-256 receipts supplied separately. Keep the raw data out of GitHub.

1. **December 11 r3 failure evidence.** The registered `research_r3/results/REPORT.md`, evaluator summaries, exact registry SHA, freeze receipts, calibration and eligible/observed status counts, quote ages, and failed-gate reasons for each delay and artifact. Use the completed registered output. The new benchmark will not train on r3 or use its outcomes to choose features or thresholds.
2. **New development evidence.** Designate separate nonoverlapping 15-minute fit and assessment cohorts and a future reserved cohort in a new registry. Supply the exact UTC ranges before any assessment. For each development phase, provide a checksummed `manifest.json` and its `kalshi.jsonl.gz` from the existing bounded exporter. The archive needs same-side executable bid/ask, top-of-book size, quote age, receipt ordering, open/close identity, and historical fee multiplier. Include all available markets in each approved phase and omit settlement results. The benchmark computes the four reaction delays from the same source. Do not use the 107-market exploratory archive for an independent claim.
3. **Engine A–K evidence.** For each development phase, supply a separate receipt-bound projection of immutable pre-decision outputs, including quote/engine timestamps, versions and missing coverage. The benchmark binds one declared numeric signal per engine and its meaning in the registry. No future or reconstructed-after-decision scores. Please include versions even for Engine C neural predictions if available. Predictions with missing families stay in the quote-only analysis and count separately in matched comparisons.
4. **Mature shadow evidence.** For BIDSHADOW-1 supply the original recorder copy, pinned original install identity, and the private snapshot receipt described in [the PR #21 handoff](SLEDGEHAMMER_MAX_ACCURACY_HANDOFF.md). For MASTER v0 supply the original frozen artifact digest and immutable recorder, verified official outcomes and timestamped quote evidence. Leave BIDSHADOW-2 and MASTER v1 sealed and separate.

No fresh eligible bundle or r3 results report was available in Codex's checkout at branch startup. Please deliver independently of desktop training so the existing task can complete.

## Executable development runner

Compute the transitive code fingerprint at the reviewed checkout:

```bash
PYTHONPATH="$PWD:$PWD/scripts" python -c 'from research_road90 import protocol_sha256; print(protocol_sha256())'
```

Add a `road90` object to the new `sledgehammer-cohort.v1` registry. It contains the printed `protocol_sha256`, an `engine_versions` map keyed by engine letter, and an `engine_meanings` map describing each exact numeric input and source. Use empty maps for a quote-only run. For a joined run supply both independent engine files. Each is `road90-engine-outputs.v1` with `phase`, `registry_sha256`, and `rows`. Each row has `ticker`, `opens_at`, `decision_at` (Unix seconds), `side`, and `engines`; each engine item has `value`, `version`, `event_at` and `received_at`. Use the 90 s and 450 s decision locks. The runner rejects duplicates and withholds stale, late, unpinned, or unavailable inputs rather than filling with zero.

Run with Python 3.12 and the repository's dev dependencies, off Oracle. `--fit` and `--calibration` are directories whose manifest and quote tape must exactly match the corresponding cohort. The registry's calibration opening interval is used for untouched development assessment; no estimator, policy cut, or probability recalibration is fitted to that interval. Run after it ends and before the reserved prospective interval opens. There is no prospective evaluation or production interface in this runner.

From an approved standalone off-box snapshot, export each development phase using the existing bounded reader. Set `PHASE=fit` or `PHASE=calibration` and use a distinct private output directory for each. Independently verify the snapshot digest before running and transfer each resulting manifest digest separately. A manifest from a different registry or phase is rejected even when its time range matches.

```bash
PYTHONPATH="$PWD:$PWD/scripts" python scripts/export_sledgehammer_registered_quotes.py \
  --registry "$REGISTRY" --registry-sha256 "$REGISTRY_SHA" --phase "$PHASE" \
  --snapshot "$PRIVATE_SNAPSHOT" --snapshot-sha256 "$SNAPSHOT_SHA" --out "$PRIVATE_OUTPUT"
```

```bash
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 PYTHONPATH="$PWD:$PWD/scripts" \
python scripts/research_road90.py \
  --registry "$REGISTRY" --registry-sha256 "$REGISTRY_SHA" \
  --fit "$FIT_BUNDLE" --fit-sha256 "$FIT_MANIFEST_SHA" \
  --calibration "$ASSESSMENT_BUNDLE" --calibration-sha256 "$ASSESSMENT_MANIFEST_SHA" \
  --fit-engines "$FIT_ENGINES" --fit-engines-sha256 "$FIT_ENGINES_SHA" \
  --calibration-engines "$ASSESSMENT_ENGINES" --calibration-engines-sha256 "$ASSESSMENT_ENGINES_SHA"
```

Remove the four engine switches for a quote-only run and declare empty engine maps. Default delays are 3/5/10/15 s. Repeat `--delay` to run a subset. The tool emits JSON to stdout. Keep raw exports and reports with private identifiers off GitHub.

- The bid label is the first size-qualified newly received bid from **decision + horizon + reaction** through the five-second arrival window. Bid-rise means a strictly higher bid; a flat bid belongs to the non-rise class. Keep this definition distinct from past tests anchored to entry fill instead of to decision time.
- The after-fee transaction label assumes one contract at the first independently received delayed ask, capped at the immutable decision ask. A repriced verified miss returns zero; absence of an executable quote remains unknown. Target hit is an executable +3¢ net sale before a competing stop and within the nominal horizon. Time to target is conditional on a verified hit. Adverse excursion flags a −10¢ executable net bid on the observed hold path. An incomplete hold path can prove a breach but cannot establish that the threshold was avoided. Exit-policy P&L uses the actual simulated delayed bid with historical fees. These are quote replays and do not model exchange queue priority or account fills.
- Quote ridge/logistic, persistence, momentum and anchored residuals are fixed specifications. The matched report compares one engine at a time on the rows it covers, also reports a complete common cohort, and tests equal weight, stronger regularization, spread interactions, out-of-fold MASTER, and leave-one-engine-out. Whole markets and label availability are purged in each forward fold. Report Brier, log loss, reliability counts and paired market-clustered differences; use no certificate of calibration from fit statistics.
- The fixed profitability/coverage cuts span 0.50–0.90 estimated profitable-opportunity probability and 0–3¢ estimated net. The report retains ambiguous opportunities in its denominator, conservatively charges unresolved selected rows their premium, entry fee, and one cent for possible exit fee rounding, and separately counts matched known exits. The 30–35¢ and 36–45¢ cohorts remain independently visible. The quantity, quote, timing, loss tolerance and probability cuts are research parameters; live risk limits and alert policy are unchanged.
- Any publishable predictive claim needs a new independent cohort, adequate market counts per bin, calibration verification and positive net expectancy under realistic delays. No candidate was trained on genuine new data in this branch before the private inputs arrived. No artifact is published for serving.
