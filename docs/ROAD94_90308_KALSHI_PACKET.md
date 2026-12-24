# Command 90308 Kalshi recording export

## What is available

PR #50's exact head `799ba8c34894cedf85175bd9c8face41ec694d13`
passed both hosted checks. Its historical training and assessment
code is unchanged. The earlier registered SQLite exporter does not
produce a PR #46 receipt-and-event-clock archive from WebSocket bytes.
The new exporter handles that path and runs the unchanged PR #46 audit
before it publishes a packet.

The authorized shared folder contained no new recordings or verified
official fee materials. The genuine packet has not been built. The
export and scoring tests used synthetic recordings, fees, quotes,
and market metadata. They establish compatibility and safeguards.

## Exact off-box execution

Use a clean research checkout with this branch, a copy of finalized
research recordings, a fresh registered cohort, and independently
pinned inputs. Use the PR #46 `sledgehammer-cohort.v1` registry. Its
registration must precede fit. Each exported phase must have ended.
Fit and calibration exports must finish before prospective opening.
The exporter excludes the protected 90301 study dated December 17–21,
including its freeze gap, and runs the existing protected-window guards.
Do not relabel the historical 90301 registry as a PR #46 registration.
Each export operates on exactly one phase.

Prepare these local inputs:

- **Recording index** with `schema: road94-recording-source/1`,
  `registry_sha256`, `phase`, and `files`. Each file entry has
  `file` (finalized `ws_<epoch>.jsonl.gz` basename), `sha256`, `bytes`,
  `first_eligible`, and `end_exclusive`. Use ISO UTC range strings.
  List files in chronological order. A file's entire receipt range must
  fit within one phase. Omit partial and boundary-crossing files. List
  only the finalized local copies actually inspected when establishing
  the inventory. Digest-pin the index separately.
- **Official input** with `schema: road94-official-input/1`,
  `registry_sha256`, `phase`, and `markets`. Each ticker maps to the
  existing PR #46 market evidence record including `market_metadata`,
  `series_metadata`, `rule_received_at`, `rule_fingerprint`, `fees`,
  `official_outcome`, and `predictions`. Predictions may be an empty
  list for quote-only replay. Use exact official captured rules and
  settlement results. Keep immutable forecast receipts when assessing
  locked models. The quote archive itself carries no settlement label.
- **Fee documents** kept as the original verified bytes in a local
  directory. Name each file by its lowercase SHA-256, without an
  extension. The per-market `fees.schedule_sha256` must match that
  file and the multiplier must be effective for the whole contract.
  Have the data owner verify that the document is from Kalshi and
  that the quoted multiplier applies to KXBTC15M at those times.
  The export checks the bytes, ticker, multiplier and effective dates.
  It does not derive a multiplier from arbitrary document contents.
  Missing or unverified official fees keep the packet blocked.

Run from the repository root. Choose a new output directory under an
existing writable parent.

```sh
export PYTHONPATH="$PWD:$PWD/scripts"
export SLEDGEHAMMER_OFFBOX_WORKER=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -m export_road94_kalshi_recordings \
  --registry "$REGISTRY" --registry-sha256 "$REGISTRY_SHA" --phase "$PHASE" \
  --recordings "$SEALED_RECORDINGS" \
  --sources "$RECORDING_INDEX" --sources-sha256 "$RECORDING_INDEX_SHA" \
  --official-evidence "$OFFICIAL_INPUT" --official-evidence-sha256 "$OFFICIAL_INPUT_SHA" \
  --fee-schedules "$FEE_DOCUMENTS" --out "$NEW_PACKET_DIR"
```

For each phase, copy the command's four fields `quotes`, `quotes_sha256`,
`evidence`, and `evidence_sha256` into a separately hashed
`road94-selective-packet/1` descriptor under `packets.<phase>`.
Use the same registered `registry` and `registry_sha256` at the top
level. Record the packet manifest and evidence digests independently.
The command will never overwrite an output directory. A directory
left behind by an interrupted final publish lacks the completion
manifest. Use a new path for the next attempt. Complete packets feed
the existing PR #50 freeze and assessment commands. [Training handoff](ROAD94_90305_RECORDING_TO_MODEL.md#run-on-an-authorized-offline-worker)

### Replay semantics

Book state is reconstructed from synchronized snapshots and sequenced
deltas. Reconnects, sequence gaps, and invalid books suppress output
and prevent a short resynchronization from bridging the recorded
quote path. Fractional displayed sizes come directly from the best
resting levels for each side. Opposite resting bids imply executable
asks under Kalshi's binary book convention. An empty side or crossed
book emits no quote. Displayed liquidity remains an observation.

The exchange clock is read only from an explicit compatible
`msg.ts_ms` or timezone-bearing `msg.ts`. The local clock uses the
recorded `received_at`. At export observation time, `t=receipt_t` and
`quote_age=0`. The original exchange event time remains independently
recorded, with `event_t <= receipt_t` and both clocks inside the actual
market window. Exchange-clockless snapshots can synchronize the book.
They never create a two-clock output row. Receipt-only recordings need
separately sourced event-time evidence before they can pass PR #46.

Input SHA-256 checks bracket each bounded gzip scan. Quote rows spool
to a temporary SQLite database and stream out market by market.
Final output is checked for exact market and evidence identities,
fresh executable depth, quarter-hour bounds, confirmed official
outcomes, and immutable model-clock fields. The manifest publishes
last and binds the evidence input, recording index and archive bytes.

## Identical target-hit fields across horizons

The published PR #44 replay passes each prediction's own horizon to
its deadline and keeps model/side/horizon identities in the evidence.
A fixture with its first target observation at second 14 correctly
misses the 10-second horizon and reaches the 20-second target. Two
later horizons can both legitimately hit the same target. Missing
coverage stays unresolved.

The same fixture exposed a separate collapse in the frozen PR #44
execution path. It first matches the recorded decision's raw ask,
then compares the delayed ask **plus slippage** against that raw ask.
For an unchanged 25% ask and 0.5 percentage points of modeled
slippage, both tested horizons return `entry_repriced` before any
exit comparison. With zero slippage they return `deadline` and
`target` respectively. This confirmed reproduction does not identify
the deployed writer. Existing registered replay code and scores were
preserved. For fee-aware appreciation under its separately defined
cohort, PR #50 already requires the delayed raw ask to meet the
decision limit and incorporates per-fill slippage in execution cost.

The new reference audit scores **displayed bid touches** for each
locked forecast's own target and deadline. It cannot establish fills.
Use it on an eligible mature export to trace observed quotes
independently of the fee and entry gate:

```sh
python -m research_road94_horizon_hit_audit \
  --registry "$REGISTRY" --registry-sha256 "$REGISTRY_SHA" --phase "$PHASE" \
  --quotes "$NEW_PACKET_DIR" --quotes-sha256 "$QUOTES_SHA" \
  --evidence "$NEW_PACKET_DIR/evidence.json" --evidence-sha256 "$EVIDENCE_SHA"
```

To identify the production root cause, review the exact writer revision
and one authorized matured sample containing decision ID, horizon,
target, status, and matched timestamped quote path. No live service
or production ledger was accessed for this command.
