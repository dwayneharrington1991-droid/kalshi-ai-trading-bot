# Command 90337 direct FLIP training

## Why the reported run can return zero

The reported 27 of 65 files, 111 markets, zero labels and zero fitted
models are Claude's counts. The worker logs and data were unavailable
here. The legacy `research_road90_training_run.py` job joins order-book
quotes to predictions from `shadow_*.jsonl` and fits inverse-Brier
MASTER weights for the registered 15-second ask-rise study. Its
registered probability sources are Engines D and J. Empty or
incompatible shadow logs leave it with no candidate decisions. A
successful legacy scan does not fit the four FLIP specialists.

The direct PR #50–#53 path consumes PR #46 order-book observations.
It does not require shadow predictions or BTC forecasters. One
handoff dependency still made it brittle. PR #46 could estimate a
peak model, then omit that artifact when no strict high-upside rows
qualified. The historical specialist runner required the resulting
artifact even when smaller fee-positive dynamic opportunities existed.

This revision adds a preregistered `direct_quote_fit` mode to the
existing historical runner. It reuses the PR #46 ridge peak estimator
on completely observed paths from the early fit partition. It applies
that fixed estimator to disjoint later fit markets and then uses a
separate calibration window for the four existing specialists. It
consumes the same packet audit, checkpoint schema, fee-aware target
labels, price bands, and existing 80/85/90/94 operating points.
No concurrent exporter, scorer, or recorder is introduced.

The labels also keep already-visible rebounds out of anticipatory
hits. This uses the existing causal prefix marker. Later reversal
confirmation is never used as a feature or as a decision-time filter.
The label keeps the original execution stages and preserves late or
unresolved observations in the report. Reported support distinguishes
economic opportunities, missing features, distinct markets with
resolved positive and negative labels, and unresolved rows per family.
Zero fitted families can arise even with many recorded markets.
Five independent positive and negative markets per family, on both
fit and calibration, remain required by the existing fitting code.

## Exact execution on Claude's worker

Use an isolated checkout, the existing [sealed exporter](ROAD94_90308_KALSHI_PACKET.md#exact-off-box-execution)
and a fresh, independently pinned PR #46 descriptor. Fit and
calibration must have matured and prospective collection must not
have started. Keep the earlier 90301 and all other protected windows
out of the new registry. Preserve the original model and sources for
existing studies.

In the new registry, set `road94_flip_history.target_source` to
`direct_quote_fit` and `road94_flip_history.peak_fit_end` to an ISO
UTC timestamp at a 15-minute boundary strictly inside fit. The early
partition ends at that boundary. Allow enough early fully observed
markets to fit the peak and later markets with independent examples
of both classes. Register the same existing target string
`KXBTC15M_EXECUTABLE_PRE_ONSET_APPRECIATION`, an eligible `horizon_s`,
the frozen `slippage_fraction_per_fill`, `score_cutoffs` equal to
`[0.8, 0.85, 0.9, 0.94]`, and the revision's `protocol_sha256`.

```powershell
$env:PYTHONPATH = "$PWD;$PWD\scripts"
$env:SLEDGEHAMMER_OFFBOX_WORKER = '1'
$env:OMP_NUM_THREADS = '1'
$env:OPENBLAS_NUM_THREADS = '1'
$env:MKL_NUM_THREADS = '1'
python -c "from research_road94_flip_history import protocol_sha256; print(protocol_sha256())"
python -m research_road94_flip_history freeze --config $Config --config-sha256 $ConfigSha --checkpoint-dir $FitCache --out $FrozenModel
```

Pin the resulting model digest outside the worker before prospective
opening. It binds the peak model, methods, registry, early partition
boundary and the development packet hashes. Inspect `phase_support`
before interpreting `unfitted_families`. The direct mode has no
`--target-freeze` argument. Registries with the external PR #46 target
still accept that argument with its independent digest. Reuse the
existing worker lock and keep the original archives sealed. Only
resume with the same phase inputs and checkpoint identity.

After prospective maturity, run:

```powershell
python -m research_road94_flip_history assess --config $MatureConfig --config-sha256 $MatureConfigSha --model $FrozenModel --model-sha256 $FrozenModelSha --checkpoint-dir $AssessmentCache --out $NewReport
```

Use the same registered fit and calibration hashes in the mature
descriptor. The assessment reads only the matured prospective phase
and the pinned fitted artifact. Analyze the lowest bands and
10/15/20-second lead at each human reaction scenario. The output
reports modeled quote execution. Independent verified fill and alert
receipt evidence is required to establish realized returns or measured
usable lead. The 80% review level, 90% primary objective and 94%
long-term objective remain research criteria. Existing actionable
delivery qualification and approval remain in effect.

## Evidence and blockers

No fresh eligible packet, sealed raw archive, or new verified fee
evidence was present in this Cloud workspace. Claude needs the
existing PR #51 inputs with sequenced quotes for both sides, actual
source and receipt clocks, displayed size, official contract rules
and settlements, and fee evidence for each market. All windows must
be independently pinned and temporally eligible. An old file count
cannot substitute for those inputs or prove adequate low-price
positive and negative support.

Local fixtures verify that a six-market early peak fit is unchanged
by later prices, that checkpointed quote paths create fee-aware labels
without shadow forecasts, and that visible rebounds cannot become
hits by changing the requested lead. They provide no genuine accuracy
or profitability evidence. No new BTC features were fitted. PR #54's
hosted tests are marked failed. Its detailed log download was denied
by the configured endpoint. The cause was not inferred from the
aggregate status.
