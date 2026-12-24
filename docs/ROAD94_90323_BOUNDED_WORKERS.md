# Command 90323 bounded research workers

## Scope and evidence

The owner reported 3.2 GB working set and 6.5 GB private memory for
the old shadow pass, and 900 MB working set and 4 GB private memory
for the old training task. Those desktop readings were not repeated
here. The published integration branch `883dbe9` contains the
separate rotated-recorder stall fix and fee-independent base rates.
The shared transfer folder had no new eligible fee-verified Kalshi
packet. No genuine FLIP model was trained or promoted in this run.
[Existing protected pipeline and execution inputs](ROAD94_90316_FLIP_OPERATING_POINTS.md)

The old shadow path decoded the entire gzip stream into lists,
rescanned it per component, and retained every price model in the
parent. The task now streams with a 1 MiB line ceiling, retains at most
128 causal grid states per tick, and shares the snapshots among the
existing components. Each cached price model runs in a separate child,
one at a time, with one load covering the three decision contexts.
Failed or timed-out models remain identified in the shadow manifest.
The existing Engine C, Engine J, MASTER, SELL monitor and FLIP
readiness outputs remain wired under one run ID. Existing
checkpoints and local model caches are read as before. Completed
shadow ticks retain the existing flushed log. An interrupted shadow
pass leaves its unique log and the next schedule starts a new pass.

The legacy MASTER task now puts shadow decisions and quote ranges
in indexed SQLite scratch tables and joins one market at a time.
Its per-file commits include reconstructed book state and its label
commits track completed markets. An identical input snapshot resumes
after an interrupted file or market transaction. The cache identity
binds source paths and SHA-256, protected intervals, label definition,
and loader source. The legacy 15-second ask-rise definition and
inverse-Brier fit are retained. This remains a development allocation
study. It cannot stand in for executable FLIP labels. The sealed
PRs #50–#53 specialist pipeline retains its existing checkpoints
and adds the shared worker slot and process memory ceiling.

## Exact off-box handoff

Preserve the existing tasks and their arguments outside the isolated
working copy. Before re-pointing the two legacy research tasks,
drain their old invocations so that a job without the new lock
cannot overlap a cooperating job. Use the same dedicated local
Windows user for both tasks and for the registered FLIP run. Both
entry points and the PR #53 CLI cooperate through the stable
`%USERPROFILE%\.kalshi-research\heavy-research.lock`. Leave the file
in place. The OS releases the lock on process exit, including
interruption. Keep the existing task-level IgnoreNew setting. The
shared lock covers different tasks, which that setting alone does
not coordinate. No task was changed in this review.

Run these commands individually from the isolated checkout root
using the existing authorized research Python environment:

```powershell
$env:PYTHONPATH = "$PWD;$PWD\scripts"
$env:HF_HUB_OFFLINE = '1'
$env:OMP_NUM_THREADS = '1'
$env:OPENBLAS_NUM_THREADS = '1'
$env:MKL_NUM_THREADS = '1'
$env:ROAD90_SHADOW_MEMORY_MIB = '3072'
$env:ROAD90_TRAIN_MEMORY_MIB = '1536'
$env:ROAD90_FLIP_MEMORY_MIB = '1536'
python scripts/research_road90_shadow_pass.py
python scripts/research_road90_training_run.py
```

For the registered FLIP job, set `SLEDGEHAMMER_OFFBOX_WORKER=1`
and keep using the PR #53 packet, model and checkpoint arguments
after creating the protocol fingerprint from this revision. To
reproduce a previously registered run, use its original revision and
keep it outside a concurrent slot. Continue using the sealed PR #51
packet exporter for verified fee-aware paths. No old checkpoints are
migrated. Re-run a stopped legacy training invocation against the
same finalized files and protected-window file. Input changes create
a distinct checkpoint.

The defaults are 3,072 MiB for shadow and 1,536 MiB for either
training worker. Windows uses a native job-wide committed-memory
ceiling for the shadow parent and its descendants. A worker that
cannot attach its job fails before running the scan. Linux uses a
per-process address-space ceiling. The shadow child also inherits
the OS lock until it exits, even if its supervisor is killed.
Address space, Windows commit, private bytes, and working set are
different measurements. Validate native model compatibility and
elapsed time on the actual Windows worker before enabling the new
task actions. A model that cannot load within the verified budget
must be reported as unavailable. This review did not execute Windows.

## Regression and resource evidence

A controlled gzip fixture with 50,000 records and 206,950,000
decoded bytes streamed in 3.013 seconds with 338,022 bytes of peak
traced Python allocation in this Cloud run. This measurement covers
the reader only. It is neither total process working set nor a
Windows benchmark. Tests also check the full-context versus
compressed-grid parity, one child per model batch, isolated model
failure, a refused 256 MiB allocation under a 128 MiB Linux limit,
shared slot exclusion and OS release after a killed worker, and
rollback and resume after an interrupted quote-file transaction.
