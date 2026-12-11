# Six-day research backlog

Dates in this runbook use Mountain Standard Time. Use the UTC bounds in the actual manifests. All studies are research-only. Preserve the current 8768 model and threshold, experimental BUY pause, exact r3 fingerprints, both MASTER proposals, the 8770 code freeze and the enrolled BIDSHADOW-2 registration.

## Existing and proposed jobs

| Study | Code, input and execution | Executor and readiness |
|---|---|---|
| Authoritative r3 bid and joint forecasts, reaction delays 3/5/10/15 s | `38ae6750a590ac5c7002bb9af42848f1cec0bb69`, registry `63e32d7379bb0cf06b84f7f4bbba5b7c114e656d98995b073211ee7668ef47eb`. Phase manifests bind the private quote archive and fit/calibration/forward spans. Use `sledgehammer_desktop.py` with its original freeze/eval job definitions. Fit ends Dec 8 9 p.m. Freeze Dec 9 9 p.m. through Dec 10 3 a.m. Forward tape matures Dec 11 7 a.m. | Existing Windows task and Oracle read-only export timer, as documented by Claude. Current task state and private receipts were unavailable in Codex. The existing freeze jobs remain first and keep their existing gates. |
| r3 Engine C, Coinbase and Kraken | Same frozen code and registry. Examples need quotes plus source-verifiable 10-level books. The exact pinned CPU trainer runs the fit/calibration comparison. Development diagnostic only. Keep the 4 GB physical and system commit requirements in this proposed scheduler patch and the existing disk check. | Same Windows task, subject to the dedicated Torch interpreter and measured resource preflight. The prior small-scale 2.6 GB estimate extrapolates from half-scale and below. No full-size Windows measurement. Use an already authorized persistent Linux worker only if explicitly adopted instead of the desktop job. |
| r3 exit confirmation | Same frozen code and quote receipts, same forward close. The existing task runs `research_exit_confirmation.py` against the immutable forward archive. | Existing desktop task reported, no new runner. Report matched opportunities, unknowns and whole-market uncertainty with after-fee economics. |
| MASTER v1 executable heads | Reported 8770 build `c41eddd` matches amended manifest `master-v1-executable-20261214-proposal-a078c34.json`, digest `8ec8e06adfd3f0e2f29e8deb3a76cee7891fed91007b15f8fc9b5838abe448cb`, adopted by Claude at 6 p.m. MST on Dec 6 after the live recorder match. Six independent heads: future bid, target hit, time to target, adverse excursion, deterioration, expected net. Use `research_master_feature_packet.py` then `research_master_executable_labels.py` for separate fit/calibration/forward receipts, and `research_master_v1_frozen.py freeze/evaluate --head` at pinned `f53da14bcfca488bac12f3b2fc9e7cd51ab059af`. Calibration ends Dec 16 1 a.m., freeze closes Dec 16 7 a.m., forward data mature Dec 17 11 a.m. | Recorder running according to Claude. The adoption receipt explicitly says export, feature, label, freeze and evaluation jobs are not scheduled. Opening, FIRST 6 MIN, MINUTE-6 FINAL and FINAL 5 MIN require separate reference inputs and registrations. |
| Joint temporal GRU | Exact separately pinned proposal `joint-temporal-20261218-proposal.json`, digest `7c7daeb042924f4083a50c4417492698bd32026e1d0564a7abe829349c52f456`. One architecture and 5 s delay, 60/120/180/300 s by side. Fit begins Dec 17 9 p.m., calibration ends Dec 20 1 a.m., freeze closes Dec 20 7 a.m., forward tape matures Dec 21 11 a.m. | No provisioned persistent executor. Requires Torch CPU, 2 GiB available RAM and 2 GiB disk, exact fit/calibration/forward quote receipts. Evaluation compares bid persistence, midpoint and empirical bid changes. |
| Liquidity-tail confirmation | `liquidity-tail-20261222-proposal.json`, digest `8363783ffe4ac5adcf9d5a6512c2c9da001e7f88b0de515ea37b519666c528d5`. The only input is the forward quote archive after Dec 23 5 a.m. No learned artifact. Three policies on the same opportunities at 3/5/10/15 s, conservative costs, clustered uncertainty and drawdown. | No provisioned persistent executor. Requires 1 GiB available RAM and 2 GiB disk. |
| Feature-family ablations and streamed Engine C | Development-only runners are ready. Need independent producer version, units, receipt timestamps and digests for executed pressure/CVD, depth/absorption, cross-venue/volatility and derivatives. Streamed Engine C needs a separate approved study, verified quote/depth NPZs, CPU Torch, 2 GiB RAM and scratch for uncompressed inputs plus 512 MiB. | Proposal work only. No new persistent executor or genuine fit demonstrated. Prior explored 107 markets and protected cohorts are ineligible for these jobs. |
| BIDSHADOW-2 buffered follow-up | The synchronous enrolled study stays pinned. The new off-thread wrapper is a research candidate that needs an approved replacement registration, its own state and a new source/build identity review. | No installation, no active worker. If a guarded pre-start change conflicts with the 8770 code freeze, coordinate deferral with Claude instead of mixing capture methods within a study. |

## Existing scheduler handoff

Claude's export timers and Windows Scheduled Task are the only reported persistent r3 path. Reconcile against that task before enabling anything else. Preserve the current freeze precedence and exact code. Inspect the desktop stage receipts and Dec 11 summary to distinguish completed scoring, waiting input, resource failure, missed freeze and invalid or incomplete outcomes. Require valid/eligible denominators, calibration, coverage, uncertainty and after-fee economics before reporting evidence. No report was observed early here.

The optional Linux runner now supports the proposed temporal and liquidity jobs as well as MASTER. Copy the matching schedule template from `research_artifacts/schedules/` to a worker-owned private directory. Replace absolute paths and the adoption placeholder only after approval of the actual registry. Use a clean detached checkout of the manifest's code commit and the reconciled runner checkout. Preallocate a private receipt path per phase and publish the receipt atomically after verification. Each receipt binds `path`, `sha256`, `registry_sha256` and `phase`; use the quote manifest digest for a quote directory or the SHA-256 of a standalone label/feature export. Invoke from the selected persistent worker with the existing one-tick pattern:

```bash
SLEDGEHAMMER_OFFBOX_WORKER=1 /private/venv/bin/python /private/runner/scripts/research_registered_runner.py \
  --schedule /private/study/schedule.json --schedule-sha256 '<sha256-of-adopted-schedule>' \
  --state /private/study/state
```

Use one existing worker timer and separate state for each approved schedule. The lock prevents concurrent ticks for that state. Completion receipts bind the schedule and registry, stage, input digests and artifact/report hashes. The runner will resume a verified completed phase and log errors. Interrupted training restarts if time permits. Output finishing after the freeze closes is discarded privately before publication. Never deliver a forward receipt early. Existing source and label data remain private and outside Git.

## Evidence and blockers

- 8768 exact installed source `ebc02cd63fee1a8baf77f9195abeabfb3be1ad4c` was reviewed from the published perf branch. The integration cache fix did not apply cleanly to it. A three-file backport `ff98c198de07505a28fb1166acfea186b5bc36bb` (`codex/8768-journal-memo-parity`) was tested directly on the installed source base. Its 31 tests cover journal identity, bounded concurrent cache, fresh outcomes and backdated behavior. Claude reported the installed-check comparison at 6.97 s cold versus 0.125 s warm, and 66.1% versus 27.3% process CPU before versus shortly after restart. The 24-hour report is scheduled for Dec 7 at 1:33 p.m. MST and was unavailable for this review.
- The published 8770 status reports `c41eddd` and momentum identity `847121ae2b8e…`. Claude published the live identity match and adoption at `684c067`. The archived source matches the amended candidate. The older fallback proposal stays preserved. No direct Oracle connection was used. Claude added reactive containment at `06977f7` and reports p99 30 ms and max 68 ms over 3,600 unforced installed recorder steps. Containment can stop later writes after sustained staleness. It cannot bound an in-flight SQLite wait.
- A real SQLite write lock held for 250 ms stalled the original synchronous call **332.365 ms**. Under an equivalent held lock the buffered producer accepted 513 observations with zero drops, measuring **1.727 µs p50**, **17.279 µs p95** and **1.546 ms max** across 512 timed calls. This is a local stress check, with a 1,024-slot queue for the burst. The default is 64 slots. Dropped inputs, quote gaps and interrupted sessions leave durable incompleteness evidence. Previously committed pending decisions can be resumed and closed without fabricating missing prices.
- No new real-market fit or independent profitability result was produced. Engines A/B/D/F/I and J require pinned causal feature inputs, C requires approved resources and depth, E/G need matured executable tapes, and H/K need their separate official settlement and benchmark evidence. Existing models and protected windows remain intact.

## BIDSHADOW-2 snapshot and maturity-only scoring

The existing registered study matures December 13 at 5 p.m. MST. Claude's authorized exporter can use the following from the audited source checkout and a worker-owned private destination directory with mode 0700. Use the original registration for the enrolled synchronous study. The new buffered wrapper has a distinct capture policy and needs its own approval and registration.

```bash
export PYTHONPATH="$PWD:$PWD/scripts"
registry=research_artifacts/bidshadow2/bidshadow2-study-20261212.json
pin=f758b867d191534f973801134a344cb6af050b7630a298d5a19fc32944aba07e
python scripts/research_bidshadow2_snapshot.py \
  --registration "$registry" --registration-sha256 "$pin" \
  --source "/home/opc/dual-ai-alerts/scalp/bidshadow2/bidshadow2-$pin.sqlite3" \
  --destination /private/transfer/bidshadow2.sqlite3
```

The exporter opens only the registered research ledger read-only, refuses active or recovery sidecars, bounds the backup and publishes a standalone read-only copy without overwriting an existing file. Transfer that private snapshot and the independently verified `snapshot_sha256`. On the off-box worker run:

```bash
export PYTHONPATH="$PWD:$PWD/scripts"
python scripts/research_bidshadow2_evaluate.py \
  --registration "$registry" --registration-sha256 "$pin" \
  --snapshot /private/received/bidshadow2.sqlite3 --snapshot-sha256 '<verified digest>'
```

Keep pending outcomes and report incomplete capture when the recorder was contained or interrupted. An empty pending set does not prove uninterrupted observation. The ledger matches bid MAE and interval coverage against persistence. Independent execution timing and after-fee profit require a separately checksum-pinned, causally matched quote tape.
