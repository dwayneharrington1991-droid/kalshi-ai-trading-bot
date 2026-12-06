# Road to Eighty-Five resource and prediction checkpoint

PR #15 at `b77f3c1` passed exact hosted CI. This branch includes Claude's latest storage/recovery documentation at `12c7c76`. No alternate production scheduler, training job or console action was created. No change to the r3 registry or its pinned `38ae675` code, the frozen BIDSHADOW-1/BIDSHADOW-2 collection logic, the December 14 MASTER proposal, or the installed model `b50b9dc30f6d664c` and threshold 0.55.

## Engine C off-box enrollment

`research_engine_c_streamed.py` extracts valid tensor members to temporary `.npy` maps. It reads fit statistics in bounded passes, normalizes only a batch at a time, and compares seven existing architectures in sequence. It uses the same default eight epochs, optimizer, train order seed, and 128/256 train/evaluation batch sizes as the eager trainer. Each architecture writes numeric NPZ weights and a checksum-bound metric receipt for restart. Weight loading uses no pickle and compares restored inference to the actual pre-serialization output before acknowledging a completed model. It resumes at completed architecture boundaries. A failed in-flight architecture trains again.

A new approved Engine C registration needs the exact `engine_c_streamed_protocol_sha256` from `research_engine_c_streamed.protocol_sha256()`, its own eligible cohorts and full protection inventory. Use checksum-pinned `research_engine_c_examples.py` fit and calibration NPZs from venue depth plus quote archives. Scratch needs the sum of uncompressed inputs plus 512 MiB, and this optional runner verifies at least 2 GiB available memory. That floor was used for the experimental task and does not replace the existing 4 GB scheduler gate for r3 or promise a fit on a given Windows machine. Use a persistent off-box worker, one task at a time and no Oracle training:

```bash
SLEDGEHAMMER_OFFBOX_WORKER=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 python scripts/research_engine_c_streamed.py \
  --registry "$study" --registry-sha256 "$study_sha" \
  --fit "$fit_npz" --fit-sha256 "$fit_sha" --calibration "$cal_npz" --calibration-sha256 "$cal_sha" \
  --scratch "$private_scratch" --checkpoint "$private_output"
```

A local benchmark on a deterministic synthetic 3,000-row fit and 1,000-row calibration array (100 seconds × 10 levels × five float32 channels, one epoch, same 4,769-parameter gated GRU) measured 513,136 → 444,188 KiB peak process RSS (13.4% lower) and 4.472 → 3.321 seconds wall time. The maximum eager-versus-streamed probability difference was 0.000102. The larger run fails strict legacy equivalence (the changed accumulation precision and run mode are research changes); the test also verifies numeric weight round-trip parity against the streamed predictions. Those measurements are local synthetic engineering results, not Windows certification or predictive validation. The comparison evaluates calibration data and does not consume an independent holdout or promote a model. A separately frozen prospective scorer still needs an approved study before any output can justify model promotion.

## Causal pressure and matched prospective scoring

`research_causal_pressure.CausalPressure` introduces two-window executed-pressure acceleration, CVD/price-move disagreement, displayed-depth imbalance/withdrawal and cross-venue dislocation. It uses only completed receipt buckets inside one covered capture segment and keeps unobserved activity and covered zero activity distinct. Cross-venue features require both venues. Displayed liquidity is explicitly passive and cannot serve as proof of executed pressure or replenishment. Wire only a checksummed receipt-time flow export and independently synchronized book receipts. Test each feature family against the same price-only and persistence baseline in a fresh study, accounting for all missed entries, fees and delayed bid evidence. No genuine fit or signal was generated in this checkpoint.

`research_bidshadow2_evaluate.py --help` accepts the original registration checksum and an authorized immutable, sidecar-free private ledger snapshot after maturity. It reports matched price MAE versus the archived decision bid, clustered uncertainty by market, uncertainty range coverage, entry failure reasons and missing outcomes. It never interprets these as profits. The frozen ledger lacks a separate exit quote receipt timestamp, so independent execution-timing validation needs a checksum-pinned matched quote tape. Claude owns the guarded study hook and private export. No production profile accompanied this checkpoint; the previous 8768 CPU benchmark remains local-only evidence.

## Engine and dependency status

| Component | Current usable evidence | Next legitimate input or check |
|---|---|---|
| A charts | Existing chart features and reported shadow CHART2; no new fit or verified improvement | Fresh quote-aligned indicators and receipts |
| B executed pressure | Separate capture and receipt-bound features; outage and zero-volume handling tested | Complete two-venue flow and independent displayed-depth archives |
| C sequence | Seven architectures, memory-bounded development trainer, saved inference parity | Private depth and matched quote cohorts, subsequent independent test |
| D time series | Existing research benchmarks; no new independent advantage | Causal forecast disagreements on matched new markets |
| E executable scalp | Existing cost-aware branch, bid and label tooling; old 40.9% profitability report remained negative after fees | Mature r3 data and separately approved adaptive exits |
| F derivatives | Recorder/export code exists; no new fit or eligible portable model verified | Timestamped funding, OI, basis and liquidations with unit and coverage evidence |
| G calibration | Research calibration and interval assessments, no claim of meaningful qualified 85% coverage | Fresh whole-market error distributions and independent testing |
| H settlement | Separate outcome rules; no verified new label source in this workspace | Official conflict-checked settlements and correct cutoffs |
| I cross-venue | Receipt-bound dislocation and flow-difference features; earlier short lead-lag rejected | Joint receipt/depth coverage and strong price-only comparisons |
| J anticipation | Research candidate feature families only | Matched before-expansion opportunities and structural ablations |
| K reversals | Existing registered research/shadow path preserved | Separate prospective outcomes and adequate event counts |
| MASTER | Executable proposal and packet tooling preserved; no newly trained or activated artifact | Verified recorded versions, fresh phase exports, owner acceptance before data |
