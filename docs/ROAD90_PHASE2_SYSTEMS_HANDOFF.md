# ROAD TO 90 Phase Two systems

Isolated research work based on `0939ea5e2f423608f9ed2e6e3af8992cc5c7dc09`. The accuracy sprint, current venue studies and live collectors remain separately owned. All outputs here are research only.

## MASTER fitting, freeze, and released assessment

`research_road90_master_system` matches the exact market, side, decision, target and horizon. Each producer must match an explicitly supplied engine version and model digest. It weights independently fitted calibrators by their chronological reliability, caps duplicate models from the same engine family, and can abstain on stale evidence, disagreement, insufficient families or out-of-domain inputs. `evaluate` reports matched baselines, qualification and contribution metrics. Producer adapters can submit any A–K identities with matching real evidence. The repository does not establish which producers are currently installed or independently useful.

`research_road90_phase2_master_runner.py` accepts a new `sledgehammer-cohort.v1` registry with `phase2_master: {protocol_sha256, outcome_id, horizon_s, producers}`. Each producer has `name`, `engine_id`, `engine_version` and `model_digest`. Compute the protocol digest from the intended checkout. Use the earliest new cohort boundary of December 17, 2026 at 18:00 UTC and all more restrictive active registrations. Old run/source hashes remain pinned to their original commits.

Each phase folder has `manifest.json` plus `master.jsonl`. The manifest declares `schema: road90-phase2-master-packet/1`, `registry_sha256`, `phase`, `outcome_id`, `horizon_s`, `rows` and `rows_sha256`. Rows require market open/close, `ticker`, `side` (yes/no), `decision_t`, `emitted_at`, `outcome_id`, `horizon_s`, `label` and `label_known_at`. Unresolved rows use null for both label fields. Each item in `outputs` supplies `outcome_id` and a serialized `EngineOutput` as `record`. Optional `regime` and `baseline` require respective causal receipts. Use official data provenance for settlement labels and validated receipt coverage for executable targets.

```bash
export SLEDGEHAMMER_OFFBOX_WORKER=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
export PYTHONPATH="$PWD:$PWD/scripts"
python scripts/research_road90_phase2_master_runner.py fit \
  --registry "$REGISTRY" --registry-sha256 "$REGISTRY_SHA" --artifact "$ARTIFACT" \
  --fit "$FIT" --fit-sha256 "$FIT_SHA" --calibration "$CAL" --calibration-sha256 "$CAL_SHA"
python scripts/research_road90_phase2_master_runner.py evaluate \
  --registry "$REGISTRY" --registry-sha256 "$REGISTRY_SHA" --artifact "$ARTIFACT" --artifact-sha256 "$ARTIFACT_SHA" \
  --prospective "$TEST" --prospective-sha256 "$TEST_SHA"
```

The freeze command runs only in the registered development gap. The evaluate command waits until its full prospective phase ends. Training and assessment are bounded and use immutable publish-once artifacts.

## Off-box worker and local forward research

Call `research_road90_learning_pipeline.py --registry <file> --registry-sha256 <pin> --inbox <export root> --state <private local folder>` from a separately approved off-box scheduler. Use `road90_learning` with schema `road90-learning.v1`, 1–24 uniquely named fixed jobs, module dependency fingerprints and a pinned code commit. Supported types include bid, joint_bid, master, master_phase2, sell, reversal, engine_c and breakthrough. Each phase uses the existing `sledgehammer-phase-export.v1` manifest with a matching SHA in `DONE`. Use a different state root from the intake root. A tick uses bounded jobs, child runtime, export bytes and memory floors. Existing Windows schedules require independent activation and verification. The new suite exercises sealed inputs, freeze/checkpoint/release stages with a mock child, and the actual MASTER fit/evaluate path in a separate synthetic end-to-end fixture.

`research_road90_shadow_scanner` accepts typed snapshots and an injected artifact forecast function. Its SQLite cursor and immutable records commit together across both sides, repeated decisions and restarts. Provide a dedicated local database and read-only receipt adapter. `research_road90_shadow_outbox` accepts the scanner or typed monitoring outputs, checks the model roster, queues deduplicated formatted research notices and drains with an in-process mock only. No live delivery route is included.

`research_road90_flip_monitor` uses a pinned, separately qualified JSON model head and returns a research record or explicit abstention for each warning horizon. It keeps already-developing price paths separate and requires a fresh causal prefix. `research_road90_sell_monitor` uses exact known position identity, waits with stale or unsupported depth, and reconciles delayed partial fills without treating them as a closed position. The fitted SELL decision rule is qualified only for one contract. Multi-contract results are reconciliation diagnostics. The independent `research_road90_phase2_scorecard` consumes versioned ledger records with qualified labels and maintains coverage, unresolved, calibration, lead-time and after-cost calculations.

## Verified evidence and limits

- Synthetic tests include real MASTER fitting, frozen artifact reload and gating, shadow restart/deduplication, local notification latency with an injected clock, trained FLIP artifact use, delayed SELL partial fills and automatic-learning stage recovery. These are software checks.
- The upstream integration later added other MASTER, FLIP and delivery modules. Treat these candidate components as independent research. Compare as matched challengers before replacing any existing component.
- EngineOutput canonical bytes for valid records are preserved. Nonfinite clocks and mutable receipt maps are refused. The matched report reads both legacy and current v2 digest encoding, and v1 outcome readers can traverse mixed ledgers. No stored record is rewritten.
- Eligible data and actual provider deployment evidence remain separate prerequisites. Keep alerts, trading, promotion and protected studies outside these commands.
