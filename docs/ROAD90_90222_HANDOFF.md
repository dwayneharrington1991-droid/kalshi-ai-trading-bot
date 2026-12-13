# ROAD TO 90 research handoff for command 90222

Base `730d5cea15eba427738afc85ff71520829a785ae` already has fixed-target FLIP V1, a FLIP V2 formatting contract, four native forecast adapters, the registered lead-lag study, and the automatic advantage registry. Keep those and their existing evaluation definitions. This branch adds a distinct executable-bid study. No Oracle, Telegram, order or live gate changes are in this branch.

## Dynamic FLIP and BUY evaluation

`scripts/research_road90_dynamic_flip.py` fits separate price-only and within-market book-precursor gradient-boosted quantiles on complete executable quote paths. Fit rows, calibration rows and the chronological development assessment use disjoint market tickers and a market embargo. The fit stage selects neither assessment rows nor thresholds. The target is a fitted 40th percentile of the highest observable bid in the requested horizon, with a second peak quantile. It can span the observed market price range. The replay can additionally emit the fitted terminal bid and downside quantile, a separately estimated probability of target attainment, and estimated seconds conditional on attaining the fitted target. A directional onset estimate is separate. None of these values is settlement probability or a live qualification.

FLIP horizons are 5/10/15/20/30/45/60/120 seconds. The same runner tests 120/180/210/240/270/300-second price forecasts. Both sides, fractional-cent bands and the final 10/15/20/30/60/90/120 seconds get separate reporting. A candidate at or after objectively observed onset gets no advance credit. Missing quote paths remain in the opportunity denominator. The pricing comparator is bid persistence, scored on identical known paths. Market-level resampling gives paired intervals and the registered horizon/variant comparisons receive Holm adjustment. Fixed +3¢ is a reference for attainment and execution. Its target is mechanically different from a learned target, so those hit rates do not establish model lift.

Weighted, chronological estimators run on synthetic fixtures. The execution calculation uses visible one-contract quotes, the recorded fee multiplier, a 70¢ entry cap, and 3/5/10/15-second manual delays. A later quote must independently confirm delayed execution. Quote-only experiments cannot verify maker aggressor direction, wall ownership, real queue priority, multi-level fills, live delivery latency, or market profitability. The optional replay file contains research forecasts only. It is published once after the completed study and does not serve a live model. CLI runtime uses the existing off-box resource check and bounded row and output budgets.

Set `dynamic_flip_90222` in a **new** `sledgehammer-cohort.v1` registry. Use `protocol_sha256` from this module and three explicit `development_spans` named `fit`, `calibration`, and `assessment`. Each must lie within exactly one authorized development window in the enclosing registry and begin no earlier than 2026-12-17 18:00 UTC. Bind the registry SHA, phase name, count, quote archive SHA and exact range in the phase manifest, consistent with `phase_quotes`. None of the existing protected outcomes or registries are required for this study. Obtain fresh high-frequency Kalshi bid, ask, visible size, receipt age, market open/close and fee multiplier. The runner reads the three packets only after the development phases mature and before the distinct prospective phase opens.

```bash
export SLEDGEHAMMER_OFFBOX_WORKER=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
export PYTHONPATH="$PWD:$PWD/scripts"
python scripts/research_road90_dynamic_flip.py \
  --registry "$REGISTRY" --registry-sha256 "$REGISTRY_SHA" \
  --fit "$FIT" --fit-sha256 "$FIT_SHA" \
  --calibration "$CAL" --calibration-sha256 "$CAL_SHA" \
  --assessment "$ASSESS" --assessment-sha256 "$ASSESS_SHA" \
  --predictions "$PRIVATE_DIR/dynamic-flip.jsonl"
```

## Integrity fixes and evidence gaps

- FLIP V2 refuses non-finite, nonnumeric, non-appreciating and out-of-range model targets. A malformed target cannot be converted into a 100¢ exit.
- Native price adapters no longer silently round elapsed horizons up to a different model step. A request that does not align to the recorded cadence abstains.
- Five existing emission tests assumed the predictive gate was open. Their positive branch uses the mock transport with an explicitly supplied test policy, and the developing-detector integration now verifies that the default gate blocks delivery. The stale Windows-lock test uses a simulated successful process query. Runtime gate behavior and routing are untouched.
- `research_road90_settlement_scenario.estimate` projects the final average with timestamped observed samples, the authorized threshold operator and correlated future price increments. It falls silent without a complete observed prefix. Coinbase or another proxy is explicitly tagged. The public Kalshi page returned HTTP 403 from this environment. Obtain the current official terms document, exact sampling convention, effective rule digest and an eligible reference-index packet before testing settlement predictions. This scenario is an uncalibrated baseline.
- FLIP V0's quoted 84% was a different event. FLIP V1's 13 candidates and two hits per tested horizon were insufficient. Claude's committed zero-shot report found no MAE improvement over persistence. These are historical published summaries and were not used to choose model settings. The local 107-market archive is December 1–2 and has already been examined. No new eligible trade tape was available.
- Live engine participation, clock/latency on a running collector, realized profit, newer official settlement terms and actual prediction precision require separately authorized evidence. FIRST 6 MIN and FINAL 5 MIN remain separate registered outcomes. Their model weights, labels and timings are unchanged here.

Additional guards score terminal direction and terminal bid error independently from peak-target attainment. Both receive matched comparisons. A causal quote rebound suppresses the anticipatory output, and the evaluation still quarantines any later-confirmed warnings that occurred after onset. Even a deadline fallback requires a new executable bid after the assumed manual delay. Post-horizon quotes can verify that hypothetical execution but cannot change the forecast's peak label.
