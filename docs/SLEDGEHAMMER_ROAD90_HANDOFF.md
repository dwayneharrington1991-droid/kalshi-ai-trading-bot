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

## Anticipatory target follow-up

Compared Claude's published `integrate/pr21-sledgehammer-matched` through `c23d57f175d661cfca4b7f0dbdd948f37c96e5f3` and recovered Copilot's `1e7b48053d3017cf5b64df9a723082140c560c64`. Keep the 78/34 r3-fit partition exploratory. The exploratory scripts use a future delayed-entry ask in the assessment selection filter, use the delayed-entry bid as a prediction anchor, and discard rows where as-of entry or exit failed their lookup. The target touch uses price history rather than a verified delayed, size-qualified sale net of fees. These differences prevent treating the reported return as a deployable decision-time policy. Recompute on fresh phase-pinned data with the decision-time cap and all opportunities accounted for. Compare both the 30–35¢ and 36–45¢ cells before judging high-price late-favorite selection.

The same command above now generates competing-stop target heads at +5/+10/+15/+20¢ after fees. Each head uses an independently observed delayed bid, the actual simulated entry cost, and a nominal horizon deadline. A qualifying quote touch starts the exit policy. The time label exists only for an executed target by the deadline. Missing eligible receipts on a triggered target withhold the probability label, and missed entries remain zeros for opportunity-level models. Maximum adverse net is the minimum one-contract liquidation net on a covered path, capped at zero. It measures exposure, without assuming a stop could fill at the trigger.

The benchmark now compares pre-decision book transitions and a separate archive reference proxy against quote-only models on common rows. The proxy uses a receipt-bounded 60-second history, side-aligned target distance, weighted average distance, drift, and volatility-normalized distance. Use the official rule archive and a licensed source with explicit index identity for any actual BRTI result. The historical archive's generic reference is not BRTI and the current official-series endpoint returned 403 in this workspace. The repo's [rule-source policy](KXBTC15M_RULE_SOURCES.md) defines how an official rule is accepted. No proxy feature is used to infer an official settlement label.

The anchored bid headline includes an exact market-cluster sign test against persistence, adjusted across the 20 planned horizon-delay cells. That test concerns the fraction of markets improved and is distinct from the paired interval on the magnitude of MAE differences. Other family and engine comparisons remain exploratory. Each profitability threshold reports an exact expected uniform-selection baseline with the same number of selected opportunities per market and band. The baseline uses the same conservative valuation of unresolved outcomes. Treat adjacent-market dependence and narrower cohort coverage as constraints on inference and use a separately registered forward experiment before promotion.

Request the same independent quote and engine packets and the registered December 11 report listed above. There is no fresh private market cohort in this checkout. Do not submit the 34 previously examined markets as a validation sample. Keep protected windows, alert delivery and production configuration intact. Copilot's paper-ledger change is preserved on its source branch and is outside this predictive patch.

## Four- and five-minute Engine C comparison

Use the same fresh quote manifests and supply one receipt-time depth snapshot per development phase. Each private SQLite snapshot must contain the existing `book_levels(venue, ts, mid, n, data)` projection. Supply independently verified SHA-256 digests. The snapshots must have no SQLite sidecars and must contain real 10-level snapshots for the chosen venue. Supply them off Oracle. There is no requirement to gather a previously examined tape again.

Compute the protocol for this separate registered runner:

```bash
PYTHONPATH="$PWD:$PWD/scripts" python -c 'from research_road90_engine_c import protocol_sha256; print(protocol_sha256())'
```

Register `road90_engine_c` in the separate development registry. Pin `protocol_sha256`, `venue` (Coinbase or Kraken in lowercase), `delay` (3/5/10/15), `window` (30/60/100 seconds), `epochs` (1–8) and `models` (the existing `deeplob_lite`, `tlob_lite`, `causal_tcn`, `lit_lite`, `lobert_lite`, `gated_gru`, and `causal_attn` names). Use Python 3.12, the repo dependencies and CPU PyTorch. The existing off-box preflight requires at least 2 GiB available RAM. The runner limits a phase to 48 hours and 4,096 paired tensor rows, with a 512 MiB maximum depth snapshot. The code uses one CPU training thread, fit-only normalization, and one shared encoder evaluation per batch for two horizon heads. A single missing horizon label masks only that label. No promotion artifact is written by this comparison.

```bash
SLEDGEHAMMER_OFFBOX_WORKER=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 \
  PYTHONPATH="$PWD:$PWD/scripts" python scripts/research_road90_engine_c.py \
  --registry "$REGISTRY" --registry-sha256 "$REGISTRY_SHA" \
  --fit-quotes "$FIT_BUNDLE" --fit-quotes-sha256 "$FIT_MANIFEST_SHA" \
  --fit-depth "$FIT_DEPTH" --fit-depth-sha256 "$FIT_DEPTH_SHA" \
  --calibration-quotes "$ASSESSMENT_BUNDLE" --calibration-quotes-sha256 "$ASSESSMENT_MANIFEST_SHA" \
  --calibration-depth "$ASSESSMENT_DEPTH" --calibration-depth-sha256 "$ASSESSMENT_DEPTH_SHA"
```

The report identifies missing depth and horizon receipts and compares quote logistic, top-of-book depth summaries, persistence, momentum and the existing neural encoders on identical scored rows. The 240 s and 300 s results each separate 30–35¢ and 36–45¢ calls. This benchmark forecasts bid rise. Use the transaction runner for competing exits and profitability; a bid rise does not establish a profitable transaction.

The official current fee and rule sources need separate receipt verification. In this Cloud workspace, the Kalshi fee schedule, fee-rounding documentation, and current series endpoint returned HTTP 403. Replay economics use the tape's historical fee multiplier, a single contract, the repository's existing entry/exit rounding, and displayed size. Do not extrapolate to quantity-dependent order rounding or claim an independently verified official fee version without an applicable official receipt.

PR #23's base was `main` at review. That target triggers the production workflow's separate test/artifact job; its production job requires manual dispatch on `refs/heads/main`. The predictive follow-up targets the research branch, so it does not trigger the main-targeted deployment workflow. PR #23 and the production workflow are left to Claude.

## Expanded gross price targets and adaptive selection

Claude's later PR #23 head `d0cd6c94f7f4d480ab0d9bae01ff1de220f1ac11` adds an exploratory target-touch study. Its reported optimistic target sale assumes a resting fill, its target price uses the future entry ask, and the cell means treat overlapping rows as independent for their tests. Preserve those comparisons as diagnostics. The transaction runner above independently tests a decision-locked policy and counts unresolved executions. It does not need the earlier 34-market split.

In addition to the preserved +3/+5/+10/+15/+20¢ net objectives, the same command now tests **gross executable bid targets** at decision ask +5/+10/+15/+20/+25/+30/+35/+40¢, rounded up to a whole cent. Objectives outside the modeled pre-close bid grid are unavailable rather than rounded down into a smaller gain. The 70¢ entry ceiling is never applied to modeled sell targets. Example paths such as 35→75¢ and 45→85¢ have exact decision-ask descriptive cells. Each target has distinct hit, time and after-fee net labels, and the report separates ending bids and maximum favorable/adverse exposure from delayed target execution. It retains observed misses and unresolved receipts. Maximum excursion is a path statistic; it does not imply the best bid could have been captured by a human.

Fixed-target reports contain matched entry-band economics, a market-clustered net interval, and a conservative net sign test adjusted across the 800 predeclared target/entry-band/horizon/delay cells. The sign test concerns how often market net was positive, distinct from net magnitude. Named paths and auxiliary ensemble comparisons are descriptive. Zero targets qualified is a valid result.

The quote and causal MASTER adaptive selectors train on the earlier part of fit and calibrate on its later part after a full-market embargo. They fit a separate probability calibrator and net estimate for each eligible gross objective. They withhold an objective without sufficient positive and negative fit-calibration markets. The cutoff is predeclared at 50% calibrated target-hit probability and strictly positive predicted net after subtracting a shared 90th-percentile market overprediction margin. The shared margin uses the most adverse residual across supported objectives in each fit-calibration market and charges unresolved net its conservative lower bound. The margin is a development diagnostic, with no promise of exchangeable future returns. Assessment outcomes do not change target choices. The report shows fixed-target expectancy and calibrated adaptive outcomes so larger potential winners can be compared against coverage and losses on the same tape.

## Fresh 36–45¢ supervised target comparison

Reviewed Claude's PR #23 through `31afb1176e6de68f06f63cee969a7fb0beca6423`. The 36–45¢, +30¢ runs are leads for independent replication. The supervised script at `7cb59d9` fits each held training block using all other blocks, including later markets. Its OOF statistics therefore are not forward-only evidence. The flow follow-up also lacks phase-bound receipt verification and can turn missing activity into zero. Keep both results exploratory. PR #23 now targets `research/road90-base`, whose tip is the checked integration parent `1b20b52`. Its latest recorded checks contain standard CI and secret scan without the production workflow. No retargeting or production workflow edit is needed.

The new tournament predeclares +20/+25/+30/+35/+40¢ executable targets at 180/210/240/270/300 seconds in the 36–45¢ band. It reproduces the earlier histogram-boosting model family on the new executable labels, compares it with quote logistic on identical rows, and measures matched lift from the book, the archived spot reference proxy, executed flow and causal MASTER. Raw quote baseline support is shown again within each feature family's rows, so differing data coverage cannot manufacture lift. The flow feature set covers executed pressure acceleration, venue disagreement, and price/flow divergence. Top-of-book transitions are proxies for order-book pressure. They do not identify individual wall depletion or absorption without receipt-proven depth and execution records. The Engine C path uses depth sequences to test whether they add information.

The fixed policy grid chooses thresholds using only expanding-training folds, after a market embargo. It requires at least 20 selected OOF markets and a positive lower market-bootstrap net bound under unresolved-fill penalties. Threshold selection is development only and may still overfit the fit period. The disjoint assessment reports AUC, Brier, loss, hit accuracy and after-fee economics against the matched baseline. AUC is diagnostic and does not measure executable profitability. Run the untouched independent prospective study only after separately freezing candidates, their thresholds and its scorer.

Compute `research_road90_breakthrough.protocol_sha256()` from the reviewed checkout. In the fresh registry, declare `road90_breakthrough.protocol_sha256`, `include_flow` (boolean) and `engine_versions` (exact optional A–K producer versions). Quote manifests and engine packets are identical to the earlier handoff. If flow is included, the private gzipped CSV fields are `venue,status,ts,mid,buy_1s,sell_1s,trade_cov_s`. Use the genuine closed-bucket **receipt** clock for `ts`. The paired JSON receipt requires `schema: road90-received-flow.v1`, `registry_sha256`, `phase`, `flow_sha256`, `bytes`, and `timestamp_semantics: closed_bucket_received_at`. The receiver independently verifies the payload and receipt digests. Do not relabel an older bucket-open or event clock to make it pass. If the field is unavailable, leave flow off in a versioned registry and record the missing source.

```bash
SLEDGEHAMMER_OFFBOX_WORKER=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 PYTHONPATH="$PWD:$PWD/scripts" \
  python scripts/research_road90_breakthrough.py \
  --registry "$REGISTRY" --registry-sha256 "$REGISTRY_SHA" --delay 5 \
  --fit-quotes "$FIT_BUNDLE" --fit-quotes-sha256 "$FIT_MANIFEST_SHA" \
  --calibration-quotes "$ASSESSMENT_BUNDLE" --calibration-quotes-sha256 "$ASSESSMENT_MANIFEST_SHA" \
  --fit-flow "$FIT_FLOW" --fit-flow-sha256 "$FIT_FLOW_SHA" \
  --fit-flow-receipt "$FIT_FLOW_RECEIPT" --fit-flow-receipt-sha256 "$FIT_FLOW_RECEIPT_SHA" \
  --calibration-flow "$ASSESSMENT_FLOW" --calibration-flow-sha256 "$ASSESSMENT_FLOW_SHA" \
  --calibration-flow-receipt "$ASSESSMENT_FLOW_RECEIPT" --calibration-flow-receipt-sha256 "$ASSESSMENT_FLOW_RECEIPT_SHA"
```

Omit `--delay` to run all four reaction delays, or repeat it to select a subset. Add `--fit-engines`, `--fit-engines-sha256`, `--calibration-engines` and `--calibration-engines-sha256` together when the registry pins the engine producer versions. For Engine C, run the earlier off-box command with `road90_engine_c.objective="large_targets"`. It trains the same existing encoder in one batched pass for all supported target/horizon combinations. Each task has its own mask and output head; tasks without enough known positive and negative fit data are listed as withheld. It compares with quote HGB and logistic on the exact same labels and rows.

[Separate collection proposal](../research_artifacts/cohorts/road90-breakthrough-20270105-proposal.json) lists distinct UTC windows after the registered December studies. Claude must confirm availability of the private collectors and snapshot export, the final producer identities, any newer overlapping private reservations, and a frozen prospective scorer. It is a collection proposal only. No collection or schedule was started from this Cloud environment, and the two new CLIs have no prospective data read path.

## Executable sell timing, causal setups and model parity

The predictive exit benchmark is `scripts/research_road90_executable_sell.py`. Its name is distinct from Claude's existing exploratory sell table and it leaves that file intact. It uses matched entries at 35–45¢, absolute sell targets at 65/70/75¢, and all five 180–300 s horizons. At 30-second checks beginning one minute after decision, the Ridge and histogram-boosting challengers estimate continuation net minus a manual-reaction sale at the check. Fit uses observed paired labels on older markets; assessment predictions never see either sale outcome. A missing bid after a qualifying trigger stays unresolved. An evidence gap before a stop/target keeps that path unverified. Fixed-time, target/stop and deterministic deterioration controls use the same entry, reaction, size and fee rules. The research reports observed paired effects and conservative net bounds, lost winners and large losses avoided. One-contract top-of-book fill mechanics do not establish multi-contract, partial fill, order queue, or account execution performance.

Register the separate `road90_sell_timing_sha256` using `research_road90_executable_sell.protocol_sha256()` on the reviewed branch, with new phase manifests and the normal study protection inventory. This command uses the existing acknowledged off-box worker check:

```bash
SLEDGEHAMMER_OFFBOX_WORKER=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 \
  PYTHONPATH="$PWD:$PWD/scripts" python scripts/research_road90_executable_sell.py \
  --registry "$REGISTRY" --registry-sha256 "$REGISTRY_SHA" \
  --fit "$FIT_BUNDLE" --fit-sha256 "$FIT_MANIFEST_SHA" \
  --calibration "$ASSESSMENT_BUNDLE" --calibration-sha256 "$ASSESSMENT_MANIFEST_SHA"
```

Offsets 0/5/10/15/20/25 s model six possible phases of a 30-second sampling loop. The audit keeps actual receipts at their original timestamps and compares observed entries and horizon bids against the dense tape at 3/5/10/15 s reaction delays. A 30-second alert loop can consume a fresh executable feed; a 30-second quote archive by itself cannot establish a five-second executable arrival window or provide subsecond order-book features.

For setup-conditioned models use the existing breakthrough command with this branch's new protocol digest. Separate features cover 15/30/60/120/180 s of strictly predecision data. The detector requires fresh contiguous observations and never pads a missing window. It tests quote sweep/reclaim, failed breakouts, support/resistance rejection, breakout depth pressure, momentum exhaustion, compression/expansion, and same-level displayed size decline. Complementary quote gaps require synchronized observations. Receipt-proven two-venue executed pressure can add flow divergence and lead proxies. These indicators neither assert verified Kalshi wall executions nor treat a spot proxy as official BRTI. The case/control diagnostic pairs detectable setups against absent setups in the same entry price, time, spread, depth and prior range strata, across distinct markets. It reports unknown outcomes separately. Treat these pair summaries as descriptive.

Engine C keeps its seven existing encoders and standard setup, with a vectorized masked loss and optional `road90_engine_c.variants` values `standard`, `robust_norm`, or `rare_hit_weighted`. The robust variant uses fit-only median/IQR and bounded normalization. The rare-hit variant uses a capped positive-class weight and an analytic logit correction, which does not replace test calibration. Run one variant or model subset at a time on a constrained worker. MASTER now reports a forward-only variant that retains improving, nonredundant market-level residual sources, and a separate spread-regime interaction when both groups have adequate fit coverage. Compare them with the existing stack on identical assessment rows.

For final-model shadow parity use:

```bash
PYTHONPATH="$PWD:$PWD/scripts" python scripts/research_road90_shadow_parity.py \
  --registry "$REGISTRY" --registry-sha256 "$REGISTRY_SHA" \
  --shadow "$SHADOW_PACKET" --shadow-sha256 "$SHADOW_SHA" \
  --replay "$INDEPENDENT_REPLAY" --replay-sha256 "$REPLAY_SHA"
```

The registry's `road90_shadow_parity` declares `model_sha256`, `feature_protocol_sha256`, `feature_names`, `decision_offsets` (such as 90 and 450), and `delay`. Packets have schema `road90-shadow-parity.v1`, the registry SHA, phase `calibration`, and source `shadow` or `replay`. Rows hold `ticker,open,decision,horizon,side,target,published,latest_feature_receipt,quote_receipt,bid,ask,bid_size,ask_size,features,target_probability,expected_net,delay,model_sha256,feature_protocol_sha256`. Epoch fields are UTC seconds. Reconstruct the replay independently from the trusted receipts. The audit catches duplicate identities, stale or future inputs, late publication, feature/output mismatches, and wrong model versions. It checks packet parity. It does not establish live service delivery, authenticity of exported inputs, strategy skill, or fill execution.

Treat the earlier January proposal as pinned to PR #25. Use a new version and digests for the changes on this branch, without replacing any prior study file or opening protected data.
