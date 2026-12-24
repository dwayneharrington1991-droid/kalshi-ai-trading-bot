# Command 90305 recording-to-model handoff

## Evidence and compatibility

The research inventory covers PRs #31–#49. PRs #31–#39 cover dynamic
targets, causal replay, separate BTC proxy studies, settlement readiness,
and MASTER coordination. PRs #40–#45 add first passage, market-block
calibration, multi-venue and multi-horizon tests, and book diagnostics.
PRs #46–#49 supply the packet audit, matched settlement baseline,
executable appreciation criterion and four model families used here.
The latest published recorder branch checked was
`codex/road94-90286-flip-live-intelligence` at `fdd89a2`.
The published Claude research branch reviewed was
`research/road90-integration` at `7cb59d9`, which contains fit-window
entry-band, bid, and target-hit experiments. They remain separate studies.
This patch adds a workflow without changing their sources or histories.

| Category | Available evidence | Baseline or limitation |
|---|---|---|
| FLIP V0 | Published 74.33%, 83.55% and 83.99% ask fades at 10, 15 and 20 seconds | Diagnostic of the same ask after a spike. Executable opposite-side appreciation was a different target. [Report](ROAD94_90282_OPERATION_FLIP.md) |
| FLIP warning and low-price specialists | Four matched V0/control pairs in one previously viewed public market, two resolved, zero opposite-bid hits for either rule | Insufficient support. No eligible Kalshi packet for specialist fitting or independent precision. [Report](ROAD94_90284_FLIP_INTELLIGENCE.md) |
| High-upside BUY and delayed exits | One retained model target in 181 public proxy candidates at five-second manual reaction, with 105 unresolved | The 76 priced outcomes averaged −$0.0267 under the development cost assumption. The proxy provides no Kalshi fill evidence. [Report](ROAD94_90282_OPERATION_FLIP.md) |
| Dynamic bid, peak and SELL | On previously published public data, 15-second peak error was 4.42 percentage points for quote-only, 4.39 with flow and 5.05 for bid persistence on 322 markets | Persistence beat learned terminal values at all 12 assessed horizons. Neither evaluation measured fills or qualified SELL. [Report](ROAD94_90254_PRICE_PATH.md) |
| MINUTE-6 FINAL | Published operational audit reported equal directional results for AI and favored side, 415/465 each | Zero directional disagreements. Brier 0.0922 for AI and 0.0905 for the UP ask, a descriptive comparator. This run did not rescore those outcomes. [Report](ROAD94_90279_MATCHED_ADVANTAGE.md) |
| Opening Combined Call, AI #1, AI #2, FIRST 6 MIN, FINAL 5 MIN and FINAL 1 MIN | No new independently eligible matched prediction and outcome packet | Each target requires its own frozen model, timestamps and labels. |
| Engines A–K and MASTER | Existing matching, ablation and frozen-ledger paths retained | Independent engine contribution remains unmeasured on the eligible Kalshi phase. Public spot/book comparisons do not establish incremental edge. [Report](ROAD94_90279_MATCHED_ADVANTAGE.md) |

The old attachment is the already explored 107-market export. The new
registered Kalshi quote and evidence packet and raw V2 ledgers were
absent. The full-path test uses a synthetic contract to verify the
causal path, retained-price target and four delay scenarios. Its
outcomes provide no new market performance result.

## Run on an authorized offline worker

Keep all files within the offline research worker. Use an independently
checksummed PR #46 descriptor, each phase's original quote archive and
official evidence, and a new disjoint registry. Assign the eligible
cohorts before any data are viewed. The recorder V2 fixed-horizon
diagnostics are a separate endpoint. The streaming SQLite join in
`research_road94_recorded_labels.load_labelled_rows` accepts only the
pinned V2 layout, corrects positions with stale names, removes the
constant target feature and leaves absent outcomes unlabelled.
Supply it only independently verified, development-only exports within
the authorized interval. Neither its gross price comparison nor its
modeled slippage value can train a fee-aware execution probability.

```bash
export PYTHONPATH="$PWD:$PWD/scripts"
export SLEDGEHAMMER_OFFBOX_WORKER=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -c 'from research_road94_flip_history import protocol_sha256; print(protocol_sha256())'
```

Add `road94_flip_history` to the new registry with `protocol_sha256`,
`horizon_s` (one of 30, 60, 120, 180, 300), `target` equal to
`KXBTC15M_EXECUTABLE_PRE_ONSET_APPRECIATION`, and
`slippage_fraction_per_fill`. Use 30 or 60 seconds to retain pre-close
coverage for the final-two-minute specialist. Keep the existing PR #46
target and fee registration. Before prospective opening and after both
development phases mature, run:

```bash
python -m research_road94_selective_kalshi freeze \
  --config "$CONFIG" --config-sha256 "$CONFIG_SHA" --out "$TARGET_FREEZE"
python -m research_road94_flip_history freeze \
  --config "$CONFIG" --config-sha256 "$CONFIG_SHA" \
  --target-freeze "$TARGET_FREEZE" --target-freeze-sha256 "$TARGET_FREEZE_SHA" \
  --checkpoint-dir "$DEVELOPMENT_CACHE" --out "$FROZEN_SPECIALISTS"
```

Each command prints the resulting SHA-256. Record both in an independent
pre-window checkpoint. The replay processes one market at a time and
commits all its decisions together. It binds caches to phase, source
descriptor, registry, target and code. Restart with identical inputs
and output path after an interruption. Completed markets are skipped
during feature and label replay. Packet validation still runs. The
numerical stage caps each read at 150,000 decisions and stops above that
limit. A cohort that exceeds the limit needs a new registered partition,
with the same development and holdout separation. The peak model uses
the early fit partition. The specialists use its later markets for fit
and a distinct window for calibration. An unsupported family is explicitly
listed and abstains.

After the prospective phase matures, supply its independently verified
descriptor and run:

```bash
python -m research_road94_flip_history assess \
  --config "$MATURE_CONFIG" --config-sha256 "$MATURE_CONFIG_SHA" \
  --target-freeze "$TARGET_FREEZE" --target-freeze-sha256 "$TARGET_FREEZE_SHA" \
  --model "$FROZEN_SPECIALISTS" --model-sha256 "$FROZEN_SPECIALISTS_SHA" \
  --checkpoint-dir "$ASSESSMENT_CACHE" --out "$NEW_REPORT"
```

This produces offline replay evidence for 3/5/10/15-second reaction delays,
using separate 10/15/20-second usable-lead requirements. It reports
first-warning precision and recall by market, coverage, unresolved and
wrong outcomes, modeled net on priced attempts, time on retained targets,
and matched Brier with quote/momentum as the simplest specialist baseline.
Peak outcomes compare the frozen dynamic target with bid persistence
on the same observed paths. A separate conditional time-to-target head
is compared with the fit median when supported, alongside a downside
probability diagnostic. Replay is distinct from measuring delivery
latency. Use the original PR #48 sealed forecast-ledger workflow to
assess actual emission/availability and to compare additional registered
Engines A–K and MASTER lanes. Forecast release still requires independent
qualification. No production hooks are added.

The inherited recorder tests need the separate V0 monitor scripts from
`integrate/road90-codex-chain` at `665b202`, supplied through
`ROAD90_MAIN_SCRIPTS`. On workers without it, collection reports an
explicit skip. A configured but invalid checkout path still fails.
