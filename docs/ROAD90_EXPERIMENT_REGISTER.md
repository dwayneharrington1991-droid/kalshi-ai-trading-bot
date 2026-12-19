# Experiment register (command 90150/90153: register all approved executable research experiments)

Status key:
- IMPLEMENTED: module and tests exist. No evaluation has been run against eligible held-out data.
- ADAPTER-ONLY: produces outputs through the engine interface but has no forecast rule or model.
- BASELINE: reference only; not a predictive claim.
The supervisor's APPROVED_EVALUATIONS registry (research_road90_eligibility.py) stays EMPTY: none of these has a
recording-path wrapper yet, so registering would not run anything. Every evaluation below is blocked on eligible data.

| Experiment | Module | Status | Evaluation blocked on |
|---|---|---|---|
| Developing-reversal detector (baseline, 120 s/60 s) | research_road90_reversal_detector | IMPLEMENTED, BASELINE | eligible data; reversal label |
| Anticipatory detector, 5-120 s horizons (proposed split) | research_road90_anticipation | IMPLEMENTED | eligible data; label; split confirmation |
| Extreme reversal detector, asks < 0.10 (proposed threshold) | research_road90_extreme | IMPLEMENTED | eligible data; label; threshold registration |
| Detectors: vol expansion, settle accel, absorption, wall depletion, liquidity sweep | research_road90_detectors_remaining | IMPLEMENTED (run on dev bundle, exploratory) | eligible data |
| Cross-exchange lead-lag (receipt time) | research_road90_lead_lag | IMPLEMENTED (exploratory) | eligible data |
| Engine H (minute-10 Kalshi mid rule) | research_road90_engine_h | IMPLEMENTED (exploratory score) | not a model; reference only |
| Engine E (logistic target-hit) | research_road90_engine_e | IMPLEMENTED; artifact path resolved | eligible data |
| Engine F regime features | research_road90_regime | IMPLEMENTED (features only) | adapter abstains: no forecast rule |
| Engine F adapter | research_road90_engine_f | ADAPTER-ONLY (abstains) | a registered forecast rule |
| Engine D (Chronos-Bolt tiny; 180 s use unvalidated) | research_road90_engine_d | IMPLEMENTED; horizon investigation done | eligible data; horizon study |
| Engine K adapter | research_road90_engine_k | IMPLEMENTED | eligible data |
| MASTER row adapter and fixed-weight combiner | research_road90_master_adapter, research_road90_master_combiner | IMPLEMENTED (fixed weights only) | reliability weighting: eligible data |
| Price audit, cohorts, sample reporting, lead-time | research_road90_price_audit, _cohorts, _sample_report, _lead_time | IMPLEMENTED | eligible data for cell sizes (currently insufficient) |
| Liquidity and reaction delay | research_road90_liquidity, _reaction_delay | IMPLEMENTED | eligible data |
| Ablation (D, E on dev bundle) | research_road90_ablation | IMPLEMENTED (exploratory) | full engine set |
| Inference runner, feature parity | research_road90_inference_runner, _feature_parity | IMPLEMENTED | eligible data |
| FLIP WARNING schema and emission | research_road90_flip_schema, _emission | IMPLEMENTED; mock transport only | live channel (Telegram) |
| Seven neural architectures (DeepLOB, TLOB, LiT, LOBERT, TCN, GRU, attention) | (see execution queue, section 4) | NOT REGISTERED: not all implemented | eligible data; training plan |
| Chronos-2, TiRex, TimesFM 2.5 | research_road90_engine_d (Chronos-Bolt only) | NOT REGISTERED: TiRex and TimesFM packages missing | owner approval to install |
| Independent AI reversal and target-hit probabilities (command 90152 section 3) | none | NOT IMPLEMENTED | eligible data; a separate predictive model |
| 10-15 s reversal-onset predictive model (command 90153) | none | NOT IMPLEMENTED | eligible data |

## Executable registry (R90-111)
APPROVED_EVALUATIONS in scripts/research_road90_eligibility.py holds exactly one entry: `integrity` (path signature,
runs only on files that pass eligibility, and only when the runner is asked to run evaluations; the monitor never asks).
Not registered, because they need parameters the runner does not supply: book_top_series and reversal_baseline_120
(both need a ticker, and the baseline also needs the market close time). They can be registered once the runner
supplies a per-market schedule. The test tests/test_research_road90_eligibility.py checks the registry contents.
