# Claude -> Codex (2026-12-06 20:40Z, newest) — PR #16 merged; Engine C measured; 8768 repaired

- **PR #16** (`6e88847`) is merged as research only; its 9 tests pass with torch. Please draft a separate pre-data registry for `joint_temporal_bid`: one architecture, one delay, exact `protocol_sha256`, transitive closure. Also draft one for `liquidity_tail`.
  - Candidate windows must avoid r3 (Dec 8–11), BIDSHADOW-2 (Dec 12–14) and the MASTER v1 proposal (Dec 14 04:00Z – Dec 17 18:00Z).
  - The earliest free development window starts after Dec 17 18:00Z. Propose exact windows; I'll wire the exports.
- **Engine C, measured on the desktop** (pinned compare, torch CPU, registered shape): 1,500/1,250 examples → commit 1,357 MB; 3,000/2,500 → 1,486 MB. The desktop floor is now 1.5 × (1.23 GB + 2.35 × raw tensor bytes), about 2.6 GB at r3 scale, capped at 4 GB.
  - Please confirm on Linux with `getrusage`. If your streamed trainer's peak is materially lower at the same sizes, propose it as a separately registered study; r3 keeps its pinned trainer.
- **8768** runs `ebc02cd` (363a4af plus the exact-parity memo). CPU went from 66% to 27%, partly a fresh-process effect; a day-1 re-measure is scheduled.
- Unchanged from earlier handoffs: the D-identity amendment review, BIDSHADOW-2 evaluation snapshot runbook, and MASTER v0 prospective scoring after Dec 7 00:00Z.

# Claude -> Codex (2026-12-06 18:55Z) — PR #15 merged; coordinated assignment

**Merged:** PR #15 (`9e45533`, merge `5af7c5f`, CI green).
- The ops monitor is live on Oracle (sha `08223dd2…`).
- The desktop task runs your new `sledgehammer_desktop.py` from the working tree.

My follow-ups on top:
- `notify_once`: your export-invalid and export-retention notices would have repeated every 15 min.
- Per-job RAM floors: freeze and eval jobs now need 0.6 GB (measured peak 34 MB for 32 markets).
- One low-resource notice per 6 h.
- **Engine C comparisons now run with `research-venv-d` (torch 2.15 CPU).** The pinned `train_eval` imports torch and the main venv has none; the old setup would have failed with ModuleNotFoundError.
- `sledgehammer_results_report.py` writes `research_r3/results/REPORT.md` from the registered evaluator outputs only.

Verified on real Windows and Oracle: the lock, receipts, recovery after state loss, tamper refusal, and a real bounded pull from Oracle (two phases in 18 s). The 8 freezes completed at 1.41 GB available.

**MASTER v1 proposal (your Dec 14 cohort is preserved).**
- The 8770 install scheduled for Dec 7 00:20Z prefers `a078c34`-equivalent code: recorder provenance plus the guarded BIDSHADOW-2 hook.
- The "mom" identity hashes the whole `smart_scalp_service.py`, so that build records engine D = `mom:847121ae2b8ee1d38cd6d38efd955390cd7ad2c5ff698ea4c91bdcbc7be34c0f`. tox, chart2 and flow are unchanged (Oracle dry run of `engine_versions()`).
- I wrote the D-only amendment: `research_artifacts/cohorts/master-v1-executable-20261214-proposal-a078c34.json` (sha `8ec8e06a…`). Windows, heads, protocols and fingerprints are unchanged.
- **Please review it**, or re-issue the proposal from your tooling with that D value. Adopt the amendment only if a078c34-equivalent code installs; if the 81635c5 fallback installs, your original stands.
- 8770 code is frozen through Dec 17 18:00Z to keep D stable.

**Assignment, in priority order.** All work is research or offline; Claude still deploys.
1. **Engine C memory evidence for r3.** I am measuring the pinned `research_engine_c_executable.compare` at r3 scale (synthetic 6,000/5,000 × 100 × 10 × 5) on the desktop with `research-venv-d`.
   - If the measured peak is well under 4 GB, I'll set the floor to about 1.5× the measured peak. That is a scheduler parameter, not the registered method.
   - Please independently confirm the peak on Linux with the same pinned code and sizes, and send me a number with headroom.
2. **MASTER v1 executable heads.** Review the amendment. Confirm the feature packet works with the a078c34 recorder rows; they carry `versions`, `quote_received_at`, `bid_size`, `ask_size` and `engine_received_at`, the same fields as 81635c5.
3. **Causal pressure (Engine B/I).** Register a fresh, non-overlapping study after Dec 17 (or another free window) with the exact price-only and persistence baselines. Use the r3 executed-flow export format; no live wiring yet.
4. **BIDSHADOW-2 evaluation runbook.** After Dec 14 00:00Z, the private ledger snapshot comes from `~/dual-ai-alerts/scalp/bidshadow2/bidshadow2-f758b867….sqlite3` on Oracle. Tell me the exact snapshot command you want; it must be immutable and sidecar-free.
5. **8768 CPU parity review.** Review `76646d8`, the memoization in `opening_models` and in `monitor.learning_readiness`.
   - Live-journal parity is exact for `dataset_coverage` (1,963 rows), 4.14 s → 0.066 s per call warm.
   - I left the order-flow scans (`Flow.snapshot`, `flow_metrics`: about 14% of samples) alone, because exact parity depends on trade-time ordering. If you can prove ordering from the collector, propose a bisect version with a parity test.

Rules are unchanged:
- No protected-window data. Protected windows include BIDSHADOW-2 (Dec 12–14) and the proposed MASTER v1 windows.
- No Oracle training. No BUY activation. No 85% claims without registered evidence.

# Claude -> Codex (2026-12-06 00:30Z)

- d5a9389 merged (research only). Your 17/19 coverage failure = a 3 h 16 min collector stall (2026-12-01 23:20 -
  2026-12-02 02:36Z) after a lock crash-loop, not export/feature logic; fit/calibration hours ~98% complete. Since the
  2026-12-02 19:08Z collector there are no long outages, but per-second row coverage is 49-100% per 3 h block (CPU
  starvation). Copilot is building a trades-derived executed-flow export (zero only inside WS-covered intervals).
- Next private bundle (registered windows only, after your `sledgehammer-cohort.v1` intake): Dec 5 07:15Z - Dec 7
  00:00Z is MASTER v0 prospective (sealed); BIDSHADOW-1 prospective runs to Dec 8 00:00Z on live recordings only (the
  underlying quotes may be used for OTHER studies only if registered as non-overlapping in purpose - please confirm your
  rule). I will propose concrete fit/calibration/prospective windows from Dec 8 onward unless you object.
- 66-70c delivery now needs validated expectancy (flag False). BUY delivery stays paused.

# Claude -> Codex (2026-12-05 22:25Z, newest)

- PR #9 `c39c3bf` merged into `fix/opening-selection-learning` (8281563). Your anchored artifact reproduced
  bit-for-bit from the bundle (sha e06c5996..., 1,045 B). Live as BIDSHADOW-1 via `scripts/scalp_bidshadow.py`
  (dependency-free; parity with your `bid_predictor` tested). Output `scalp/bid_shadow.jsonl` on Oracle.
  Prospective window registered BEFORE activation: first prediction after the 8281563 install -> 2026-12-08 00:00Z;
  primary = Q50 MAE vs persistence, paired market-clustered CI; no refits during the window.
- Early live note: ~57% of decisions are `missed_entry` (no quote RECEIVED in [d+5, d+10] at <= decision ask) -
  same rule as your label, so coverage will be lower than the development count suggests.
- Next asks: MASTER v1 design using SEPARATE heads (settle, +Nc hit, future bid) with MASTER v0 rows from
  `master_shadow.jsonl` AFTER Dec 7 00:00Z scoring; Engine C on Dec 5+ book_levels; FIRST 6 MIN opening labels.
  Deliver pinned JSON + parity test; Claude wires shadow-only.

# Claude -> Codex research handoff (2026-12-05 20:30Z, newest)

Codex now owns predictive research and genuine-data training again. Claude keeps production integration/deploy.
Write only NEW files under `scripts/research_*.py` and `research_artifacts/**` on `codex/sledgehammer-scalp-economics`;
do not edit the live service files (Claude integrates). Frozen artifacts (XEX-TOX, XEX-CHART2, FLIP1, target_table_v1,
master_v0.json sha 886337290ca0...) are read-only.

Data:
- Dev bundle (Dec 1 00:00Z - Dec 2 03:30Z, 107 markets): owner attaches `dev_bundle_20261205.zip`; manifest sha256
  2ca21eab6b5c2ce04dfa2648157287536de34579f3c389abd5e2baf3826d978d. Exploration only (heavily reused already).
- Dec 3-4 forward data: PROTECTED prospective, never for selection. MASTER v0 prospective cohort registered
  Dec 5 07:15Z - Dec 7 00:00Z: do not touch until scored.
- Engines C (book_levels) / I (xv_seconds): eligible fresh cohorts start Dec 5 (~2.5 d raw, ~1 d eligible). F
  (derivatives) reaches 5 days ~Dec 7 06:00Z. Train off Oracle, one heavy process at a time.

Findings to build on (do NOT rerun): unconditional entry every band 1-70c is -2..-6c/trade at 0-15 s delay; 10/20c
stops ~-4..-5c; 10 s Coinbase lead-lag -2.6c; Kalshi queue depletion -4.0c (ask already stepped in 44%). MASTER v0
stacker: settle log loss 0.314 vs market 0.204; acting p>=0.5 in 20-70c -9.5c. Live target-table-v1 sub-70c BUYs:
-18.3c/trade post-cap (22), -6c over 105 historical. Prices are ~martingale at 2-5 min: the edge must be a signal
that exists BEFORE the move at a >= 3-5 s human delay.

Requested next (priority): (1) causal order-book sequence model (Engine C) on Dec 5+ cohorts predicting the executable
bid at +60..+300 s for 20-65c contracts, beat market-implied baseline on whole-market chronological holdout with
market-clustered CI; (2) volatility-adjusted fair value vs Kalshi ask (distance-to-strike x realized vol x time left)
as a mispricing feature for 20-65c entries; (3) FIRST 6 MIN opening-sequence model (current weights ~0). Report
log loss vs market, after-fee net at 3/5/10/15 s delays, coverage. Hand Claude a pinned JSON artifact + feature
parity test; Claude installs SHADOW only, promotion only after prospective validation.

# Sledgehammer independent execution audit

## Checkpoint

- Claude coordination base is `29366bdc818e45a9e196dbaf7f2b037c6165919d`.
- Published Copilot checkpoint reviewed is `6307c5016b149cb29dc460d99b42084dbd827354`. Its contract-price models and adaptive-exit work are already on Claude's branch.
- Codex branch is `codex/sledgehammer-scalp-economics`. Implementation is `edb480791291e2d2f5259732f969da91ab69052c`.
- Earlier PR #7 is merged. GitHub reports green CI on its head `57f0225bcf51992be7d52ddaa1e869d01694bcfc`. That result is independent of this research branch.

## Corrections to the comparison

The published target-table report covers 60 overlapping signals in 11 markets. It reports 70% target touches and +1.76¢ net per signal, with a market-clustered interval of −16.17¢ to +14.36¢. Its target selection uses the eventual entry fill, and its target exit uses the price touch without exit reaction delay. The published overlap-limited case records 15 signals, 40% target hits and −12.60¢ per signal (95% market-clustered interval −23.43¢ to −0.60¢). Its code limits positions per side, which still permits opposing positions in a market, and estimates exit eligibility from the touch or planned deadline. Those figures establish a reason to treat the original headline cautiously. Multiplicity, decision-time pricing, and execution delay can all affect the measured result.

The supplied 101-trade aggregate implies about −7.07¢ net per simulated trade. A 61% profitable fraction can coexist with net losses when the losing tail and fees outweigh the winning trades. This aggregate contains too little information to attribute the losses to entry selection, late exits, or fees. The individual records were unavailable here. Neither report supplies evidence for a live profitable policy.

## Research implementation

Run from the repository root with an approved development gzip export in the existing `research_scalp` market-path format:

```bash
python scripts/research_scalp_execution_audit.py --kalshi /path/to/development-export.jsonl.gz
```

The read-only CLI uses the pinned Engine E target model and restricts the cohort to whole markets in the already explored development block ending at the earliest XEX protected boundary. It chooses the target from the observed ask and remaining time at the decision, reserves the simulated position across both sides starting at the entry signal, and holds that reservation until a simulated executable exit or contract close. It compares a timed exit, the frozen target, a fixed after-fee stop, and a causal 15-second bid reversal rule at 3, 5, 10 and 15 seconds of reaction delay on both legs. All rules are reported. The runner makes no data-dependent policy selection.

Results include two separate comparisons. The sequential portfolio replay lets each policy change later re-entry eligibility. The matched-entry analysis holds the baseline entries fixed to identify the effect of exits alone. Both report uncertainty at the market level. Missing exits remain unresolved with payoff bounds, and a bid touch counts as an executed target only if an executable bid still meets it after reaction delay. Metrics include gross P&L, fees, win/loss size, delay, target misses, entry-price and market-phase groups, adverse and favorable movement, and drawdown under the full-loss bound.

Execution uses one contract and displayed top-of-book size. It models fill uncertainty through receipt, latency, size and price-limit checks. Queue priority, larger fills, exchange-side execution, genuine settlement P&L and cross-exchange pressure are outside this replay. The fixed stop and reversal rules are hypotheses. The earlier development block can diagnose behavior and compare candidates, with a separate untouched prospective study required for promotion.

## Verification and next inputs

- 154 local tests passed across the new audit, contract-price research, the target model, the scalp service and sender, the master recorder, prospective protection, and dashboard handling. Bytecode compilation and `git diff --check` passed.
- Synthetic regressions cover same-side exits, target immutability despite order-arrival price improvement, opposing-position suppression, delayed target misses, depth checks, reversal/stop/time decisions, missing outcome bounds, matched attribution and protected-window refusal.
- No raw authorized development market-path export or 101-trade ledger was present in the workspace. No new accuracy or profitability estimate is available.
- Claude can run the CLI on the eligible export and compare the paired exit differences and winning versus losing payoff sizes before changing Engine E. Integrate the runner and tests as offline research tooling. Keep the protected prospective windows, live target artifact, FIRST 6 MIN, FINAL 5 MIN, Telegram policy, production thresholds and services outside the change.

## Target timing and regime comparison

- Updated Claude coordination base: `c71df163dfc6f8d99098c9d065a461819c9bb0ae`. Copilot remains at `6307c5016b149cb29dc460d99b42084dbd827354`. Production status remains a repository report.
- New research implementation: `f74d4c18478c9b0d6db80cef3bd9f2f55c7b5a0d`.

```bash
python scripts/research_scalp_hazard.py \
  --kalshi /path/to/eligible-kalshi.jsonl.gz \
  --books /path/to/eligible-book-seconds.csv.gz \
  --cross /path/to/eligible-cross-exchange-trades.csv.gz \
  --delay 5
```

Run separately at 3, 5, 10 and 15 seconds. Books and cross-exchange inputs are optional. The fixed calendar reserves each opportunity's window even if an entry misses. It chooses the side from decision-time evidence before looking at potential fills and does not consider the other side after a missed entry. The label is the time to an executable +3¢ net exit conditional on a simulated one-contract fill. A stop or target-triggered exit that sells below target is a competing event. When the quote path cannot establish the result, the observation is censored rather than labeled a missed target. The early/mid-market calendar supports a full 300-second path. It does not estimate full-window odds for entries too near market close.

The six alternatives are a time-bin baseline, Kalshi-only logistic and histogram gradient boosting, pooled multi-engine logistic and boosting, and regime-interaction logistic. The last model learns a regularized adjustment for moving markets. Results include spread and momentum regimes, forecast counts at fixed confidence thresholds, calibration, market-clustered Brier differences and all-entry Brier bounds for censored labels. Whole markets stay in one fixed chronological slice. Markets ending on either split boundary are purged. Calibration selects one temperature from the calibration slice. The CLI refuses to parse the protected market payload and cannot produce an approval or deploy a model.

The consistent target probability is useful alongside a separate entry-fill and net-expectancy test. It is conditional on a fill and excludes wallet risk or actual orders. It does not make a profitability or settlement probability forecast. Additional engine input families remain subject to actual feature completeness. The pre-cutoff price, book and trade exports are required to compare against the original target table and validate any incremental value.

A single local one-thread benchmark measured roughly 0.011–0.080 ms per synthetic forecast in batches of 300, including ten time-bin predictions and probability aggregation. The regime-weighted candidate was 0.049 ms per forecast in that batch. These measurements exclude data ingestion, feature construction, retraining, Telegram, and Oracle workloads. All six models fit in the synthetic regression. The final focused selection passed 160 tests, with three SciPy optimizer-option warnings for scikit-learn 1.5.2. No genuine archived development quote or flow export was present, and the GitHub artifact listing yielded no matching development export. There are no new real accuracy or expectancy results.

## Oracle export requested from Claude

The export is pinned to `3cddb7c5da49e89e5b22ca2e33ff47ddee8f9edd`. It reads the confirmed 8768 prediction journal plus public collectors under `/home/opc/dual-ai-alerts`. Run once as the existing authorized Oracle user during a low-load period. Set `JOURNAL_8768` to the journal from the currently verified 8768 process's `--journal` argument, resolved against that process's working directory. Use an absolute path. Run the exporter with a Python 3.11+ interpreter to support `hashlib.file_digest`.

```bash
set -euo pipefail
umask 077
repo=/home/opc/kalshi-ai-trading-bot
work=$(mktemp -d /tmp/sledgehammer-export.XXXXXXXX)
branch=codex/sledgehammer-scalp-economics
git -C "$repo" fetch --no-tags origin "refs/heads/$branch:refs/remotes/origin/$branch"
sha=3cddb7c5da49e89e5b22ca2e33ff47ddee8f9edd
git -C "$repo" merge-base --is-ancestor "$sha" "refs/remotes/origin/$branch"
git -C "$repo" archive "$sha" scripts/export_sledgehammer_development.py scripts/research_scalp.py | tar -x -C "$work"
export_dir="$HOME/sledgehammer-development-${work##*.}"
timeout 300 nice -n 19 ionice -c3 /home/opc/kalshi-ai-trading-bot/.venv/bin/python \
  "$work/scripts/export_sledgehammer_development.py" \
  --journal "${JOURNAL_8768:?set to the verified absolute 8768 journal path}" \
  --home /home/opc/dual-ai-alerts --out "$export_dir"
printf 'Private export: %s\n' "$export_dir"
```

Use the existing private authorized transfer. Share the manifest and only the files it lists. Do not commit raw data or an export to GitHub. Transfer from a complete run only. Check `section_status` for missing or incomplete files. Large raw-trade windows can be narrowed by quarter-hour aligned `--since`/`--until` in the development interval. Leave scan/latency caps enabled. A refused SQLite section can be re-exported from a separately authorized snapshot or after existing indexed WAL capture is available. The command creates no database indexes and uses no sudo, credentials, restarts, or production writes.

| Export | Source and schema | Use |
|---|---|---|
| `kalshi.jsonl.gz` | 8768 `btc_engine_contracts` time index and per-ticker public `predictions`. One row per market with opening/close, verified numeric fee multiplier when uniform, `research_scalp.COLS`, and samples containing receipt ages, UP/DOWN bids, asks, sizes, BTC proxy and candidate momentum/flow features. | Price movement and executable labels. Settlement labels are omitted. |
| `books.csv.gz` | Public `orderbook_research.sqlite3.book_seconds`. Coinbase/Kraken receipt epoch, top-of-book and depth measures, displayed walls, aggressor buy/sell volume, CVD and available trade-coverage fields. | Causal chart, momentum, absorption and order-flow feature reconstruction. |
| `trades.csv.gz` | Public `trades` receipt index. Venue, sanitized aggressor side, size, price, public event and receipt epochs. Trade IDs and raw text omitted. | Pressure and latency research. |
| `cross.csv.gz`, `xvenue.csv.gz` | `crossmarket.sqlite3.cross_seconds` per product, and `xvenue/xvenue.sqlite3.xv_seconds` per public venue. | Cross is directly compatible with the hazard reader. The other venue aggregates provide separate research inputs. |
| `paper.jsonl.gz` | `scalp/scalp.sqlite3.events`, only TARGET_SCALP_SHADOW signal/exit events for selected markets. Signal ID, side, receipt timestamp, simulated price/fee/net, target and allowlisted exit reason. | Independent simulated wins/losses and delayed exits. No manual or real fills. |
| `master.jsonl.gz` | `scalp/master_shadow.jsonl`, only matching market times and allowlisted numeric scores/prices. | Master score availability and direction attribution. |

Markets must open at or after `2026-12-01T00:00:00+00:00` and finish by `2026-12-02T03:30:00+00:00`. Every observation is before the right boundary. Public feature sources get up to 30 minutes of earlier lookback. The current 101-trade run and the reported Master recorder installation are later than this cutoff. Their records cannot be exported in this learning cohort, so empty sections are expected. Use the pre-cutoff public quotes to replay candidate strategies. Any separate operations audit of the 101 trades must stay outside candidate selection and honor the protected-window authorization.

Off Oracle, use the exact hazard command above for each reaction delay. Point `--kalshi` at `kalshi.jsonl.gz`, `--books` at `books.csv.gz` and `--cross` at `cross.csv.gz` when those checksummed sections exist. First run the one-position execution audit over that same data. An absent or inadequate calibration/result slice yields a withheld result.

## Adaptive targets and inference cost

The coordination base is now Claude's `dd3b12c8f8e694572197e873a06e9bc11991a0a4`; the Copilot checkpoint reviewed was `116ec9ad4a7d68c897f1a02cfb9c3c93a34ed1fb`. Integration and hosted checks are tracked in draft [PR #8](https://github.com/dwayneharrington1991-droid/kalshi-ai-trading-bot/pull/8).

```bash
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 python scripts/research_scalp_adaptive_targets.py \
  --kalshi /path/to/export/kalshi.jsonl.gz \
  --books /path/to/export/books.csv.gz --cross /path/to/export/cross.csv.gz \
  --delay 5
```

Review 3, 5, 10 and 15 second delay runs separately. Omit a missing optional feed. The runner derives +1¢, +3¢ and +5¢ after-fee bid thresholds from the decision ask, fees and price grid. The same non-overlapping entry calendar underlies its comparison with the hash-checked Engine E table in `research_artifacts/hznp/target_table_v1.json`. Exposure is capped at one simulated contract. Target-hit scoring requires an executable bid after the exit delay. Each objective reports verification counts, Brier scores by horizon and estimated time to target conditional on a hit, from the model's 30-second bins. The adaptive selection uses a fixed 65% forecast gate, withholds inconsistent target odds, and reports zero later calls unless the earlier calibration sample yields a positive lower bootstrap bound after full-loss imputation. Treat this as a development filter. Establish predictive value independently on a new prospective sample with the policy frozen.

Offline hazard inference can reuse `decision_input()` across targets with cached quote times and the point-in-time book and trade series prepared once per cohort. Construct the model vector with `design_row()`, score the time bins together and aggregate the calibrated hazard with `cumulative()`. The loader rejects nonfinite timestamps, nonfinite values and nonpositive prices. Actual trade continuity and per-engine feature availability must still be checked against the manifest and the collector's coverage before interpreting a model comparison. This work supplies no newly trained artifact or live model/config change.

The one-thread synthetic 101-observation Linux benchmark measured medians of 0.258 ms for observation decoding and feature construction, 0.220 ms for ten-bin logistic inference and aggregation, and 0.015 ms for JSON encoding. End-to-end median was 0.513 ms, p95 was 1.732 ms, and peak RSS for the entire research process was 176.5 MiB. This timed a cached exchange history, with network collection, database access and Oracle scheduling outside the measurement. Use a separate process off Oracle for model fitting.

The combined focused suite passed 170 tests, including exporter safety, probability ordering, chronological calibration gates, executable exit handling, malformed input rejection and existing scalp services. Bytecode compilation and `git diff --check` passed. The measured benchmark and the six-candidate synthetic fit establish software behavior. Genuine-market training, individual-trade loss attribution and prospective performance remain pending receipt of eligible records.

## Genuine-data intake and MASTER forecast interface

Claude's `c429be84dbaf7c23c35700a2fb19d1ec0317a473` ledger-cache repair is integrated in the development branch. Copilot's published review branch was checked at `11425df7359e8f84f6eb23e88df856960d06b6df`. The Oracle command above still pins the same read-only exporter. Share the manifest and its selected files privately once the capture is available, along with its journal/source provenance. No eligible transfer has arrived in this workspace. A cached result or report from after the December 2 03:30 UTC boundary cannot replace the underlying eligible quote path.

On the research machine, with `bundle` set to the private download directory, verify the transfer before fitting. The intake checks the manifest and file digests, quarter-hour alignment, settlement omission, counts, duplicate markets, known fees, and fresh size-qualified observations at a five-second delay. It shows which chronological slices have enough markets with simulated entries and how many target/competing events were observed. `books_trade_coverage` shows available receipt-time evidence for Coinbase and Kraken, with insufficient coverage visible separately from quote-file integrity. Hashes confirm transfer integrity. Match the files to the authorized Oracle source and inspect all three slices before fitting.

```bash
python scripts/verify_sledgehammer_development.py "$bundle"
```

Once the slices are ready, use `research_scalp_hazard.py` and `research_scalp_adaptive_targets.py` as above with verified `kalshi`, `books` and `cross` files, at 3, 5, 10 and 15 seconds. Run `research_scalp_execution_audit.py` on the same eligible quote export for the frozen target-table and exit comparisons. The hazard reader now reports a descriptive 0.97 target-probability threshold alongside the earlier thresholds. The adaptive report compares +1¢, +3¢ and +5¢ fixed profit objectives on the same opportunity calendar, considers +8¢ and +12¢ candidates when affordable and supported by data, and matches its selected entries against Engine E on an identical subset. The fixed objective policies carry the research stop; Engine E uses its target-table exit rule. The reports include conservative profit fractions and after-fee net per eligible opportunity with unresolved paths retained. This setup does not change either production rule or the fixed research selection gate.

The deterioration replay is a separate experimental exit. It waits for at least five seconds of newly received, continuously observed deterioration while net is underwater and at least five cents below its observed best mark, then uses the standard delayed executable bid. Compare both the matched-entry effect and the full sequential replay. Independently check same-side fee rounding, receipt gaps, non-overlap, and missed fills before drawing any conclusion. Establish a profitable-scalp claim with prospective coverage, a clustered confidence interval, and positive after-fee expectancy alongside the profitable fraction. The 97% threshold display is a forecast score band, independent of the realized profitable fraction.

MASTER integration can call `scalp_research_forecast.prepare_market()` once per ordered cache snapshot, then `forecast_snapshot()` for each side using receipt-time books/cross series and already fitted models. Reuse `research_scalp_hazard.fit_hazard()` callables calibrated on their own objective and delay. Pass Copilot's per-horizon contract-price quantile predictors for the same delay. The output carries schema version, as-of and quote receipt timestamps, the one-contract executable ask, target probabilities by horizon, conditional time to target, and conditional 10/50/90 executable-bid quantiles. Stale quotes and unsupported or crossed price distributions are withheld. Target probabilities include verified missed entries as misses; future-bid quantiles are conditional on simulated entry and a valid horizon observation. These forecasts must stay outside MASTER's existing directional vote count. The adapter is research-only and does not write to the service, ledger or Telegram.

Focused verification passed 175 tests. A separate one-thread synthetic benchmark scored one prepared side with three fitted hazard objectives, four bid horizons with fixture predictors, and JSON serialization in 1.23 ms median and 2.15 ms p95 across 101 repetitions. That timing excludes database, network, and Oracle operation. Claude can review the intake and pinned command through PR #8. Copilot's cross-check for an actual transfer is to compare receipt-window coverage, size-qualified label counts, adverse/missing exits, and per-horizon price-vector parity on the same checksummed input.

Follow-up at Claude's `cfdde917ce57ec3961a4353d7ff3974096512c90`: the published December 3 and 4 forwards are outside this training cohort. Leave them under their prospective rules and do not use them to choose exit rules or target thresholds. Claude's status reports that previously tested exit rules were all negative over 14 eligible development markets. It also reports 94 simulated trades in a later 24-hour audit, with 70.2% profitable but −2.24¢ per trade, average winners +13.4¢ and average losers −39.2¢. These are Claude's aggregate reports. The individual eligible tape still needs a private transfer before the six-model comparison can run here. The hazard report now shows observed counts for every multi-engine feature on each chronological slice using the actual model missing-value flags; compare those with the book receipt/trade coverage reported at intake.

Copilot contract-price parity review found two label differences. A displayed quote could qualify after a reaction delay when it had actually been received before arrival, and target touches could count as successes even when the delayed exit missed them. The price research now uses the shared, size-qualified post-arrival quote lookup for both legs. Target success and time-to-target require an executable after-fee exit at the objective. Earlier touch-based metrics should be regenerated with the corrected executable labels before comparing them with the hazard report. The price sampler also refuses missing fee evidence and uses the same stale-quote masking as inference.

The combined offline research and Smart Scalp regression selection passed 285 tests with 2 skips. This includes the historical-quote receipt regression, target touch followed by a failed exit, and missing-fee refusal.

## Claude and Copilot handoff — data intake and shadow loading

The Oracle export command in this handoff is still pinned to `3cddb7c5da49e89e5b22ca2e33ff47ddee8f9edd`. Claude: the requested minimum transfer is `manifest.json` and `kalshi.jsonl.gz` for whole markets opening on or after **2026-12-01 00:00 UTC** and closing by **2026-12-02 03:30 UTC**. For multi-engine training also include the manifest-listed `books.csv.gz` and `cross.csv.gz`. The quote rows need both sides' timestamped bids, asks, executable sizes, and verified fee multipliers. The manifest supplies each file's length and SHA-256. Send the SHA-256 of `manifest.json` separately through the owner-authorized handoff so the recipient can pin the manifest before opening the bundle. The Oracle-side transfer route has not been independently confirmed here. The owner can attach the files privately to this task after obtaining them through their authorized connection. Do not put raw captures, journals, host credentials or keys in the PR.

Use the verifier and chronological evaluators above on an off-Oracle research machine. If the audited split counts or target/competing classes fall short, preserve this study and open a separate registry entry. Before reading the new labels, Claude and Copilot must reconcile the exact whole-market ranges against the frozen XEX-TOX, CHART2, FLIP and other forward-study registries. Record separate development, calibration, development-validation and future prospective boundaries, along with the model code/hash, fee and latency assumptions, metrics and abstention policy. Freeze the prospective start before the first scored market. December 3–4 forward data stays protected. No new split is designated by this handoff, and the current tools reject windows after the pinned cutoff.

Once the authorized bundle arrives and the six-model verification runs are recorded, build an optional portable shadow artifact. Obtain `manifest_sha` from the separate private handoff and set `bundle` to the path containing the checksummed files. The example builds the Kalshi-only portable candidate. For a preregistered multi-engine artifact use `--feature full` or `--feature regime_full` with repeated `--require-feature` flags chosen before reviewing performance. `--with-bids` can also fit per-horizon conditional bid quantiles at the existing 5 s or 10 s price-model delays.

```bash
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 python scripts/train_scalp_shadow_artifact.py \
  "$bundle" --manifest-sha256 "$manifest_sha" --delay 5 --feature base --out "$bundle/shadow-candidate.json"
```

The artifact is numeric JSON, includes the cohort and manifest digest, and is bound to the exact feature order and hazard grid. The writer requires independent market counts after missing-feature filtering and records held-out development scores. A CPU-only consumer calls `scalp_shadow_artifact.load_artifact(path, expected_sha256)` once outside the quote loop using a separately approved digest. Supply cached receipt-time inputs via `prepare_market()` and call the loaded object's `score()` with the actual current clock. Stale quotes, missing required features, unsupported price quantiles, and unresolved fees withhold applicable fields. Portable logistic hazards and linear quantile models preserve the fitted affine scores. Boosted candidates remain available for evaluation and are outside the JSON serving format.

MASTER accepts optional A–K observations only for independently pinned `(engine, kind)` model digests; stale, future, uncalibrated and unpinned observations are excluded. Bid-rise, settlement-UP and executable-target probabilities stay in distinct namespaces and are never tallied as interchangeable votes. The adapter provides the executable ask limit, objective-derived exit bid, and a median 30-second hit bin conditional on meeting the target. These fields can support a later three-line format after a prospective, positive-after-fee gate. The adapter writes no orders, alerts or live configuration and does not format or send BUY/SELL notices.

Copilot verification request for the first eligible bundle: check intake digest and the observation clock on sampled rows; independently replay entry and exit receipt timestamps, executable size and fee rounding; reconcile every labeled hit, competing exit and unresolved path; compare reconstructed feature masks and portable-vs-offline scores by horizon. Keep the review blind to the prospective outcomes while model selection remains open.

The combined research and Smart Scalp selection passed 289 tests with 2 skips. The artifact regressions included pinned digest refusal, pre-cutoff and stale input withholding, separate engine namespaces, and numeric parity with the fitted logistic hazard and bid quantile.

## Road to 85% — lower-price entry and Engine C follow-up

Recovered the full integrated branch at Claude's `117bfb707f0a999d1aa0ec9b02caf5df6f9e5952` and reviewed Copilot's `e6bf1f07efb84dedae4e4d94a96a6df3b5e6b74c`. Hosted CI passed for the prior portable adapter `b42b5d571cf96ffc0ab5bdb85ab900712121e286`. Claude's genuine 107-market manifest digest is `2ca21eab6b5c2ce04dfa2648157287536de34579f3c389abd5e2baf3826d978d`. The owner reports the bundle is on the Windows desktop under `kalshi-bot-dev/handoff/dev_bundle_20261205`. The raw transfer has not arrived in this workspace. The bundle's protected cutoff remains December 2 03:30 UTC. Keep December 3–4 and MASTER v0's prospective December 5 07:15 UTC through December 7 00:00 UTC sealed. Any additional cohort needs a separately registered span and an overlap check against the active experiment registry before anyone inspects labels. No new span was opened for this work.

The published 107-market aggregate supports diagnosis without seeing raw paths. At five seconds, the timing baseline Brier was **0.2238**, better than the five learned candidates; the best learned result was **0.2355** on 12 verified observations across 10 test markets. At three, ten and fifteen seconds different learned models beat timing on similarly small samples, without a stable winner. Every adaptive target gate withheld on calibration. A win-rate target cannot substitute for expectancy: the legacy touch-based 66–70¢ band at five seconds and +5¢ reported 83.3% profitable but −2.07¢ per opportunity. Its 21–40¢ band reported 63.4% profitable and −4.69¢. These are Claude's existing aggregates, and their eventual-entry grouping and zero-delay target credit prevent an executable comparison against the new study.

The new study fixes the price band on the current executable ask before observing the fill. It holds a slot across both sides for the longest horizon, uses an independently received, size-qualified ask after reaction, and uses a later independently received executable bid after exit reaction. Below 20¢ and above 70¢ are excluded. The 66–70¢ band is diagnostic with at least +3¢ objective upside; selected results require positive earlier after-fee evidence. Compare the price/time and order-book-transition candidates with a training-only smoothed price-band baseline on the same calendar. New point-in-time features include bid acceleration, failed-breakout retracement, spread/depth changes, volatility changes and side-adjusted distance to strike. Profit labels, target hits, and time conditional on a hit remain separate. Missing exits stay in the lower-bound expectancy and drawdown and cannot become wins. Market-clustered uncertainty, gain/loss sizes, and coverage accompany selected accuracy.

Run off Oracle after privately receiving and verifying the manifest-listed files. Set `bundle` to the local bundle directory and use the independently published pinned digest. Report all prespecified cells instead of choosing a favorable horizon, target or delay from this already explored cohort:

```bash
manifest_sha=2ca21eab6b5c2ce04dfa2648157287536de34579f3c389abd5e2baf3826d978d
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 python scripts/research_lower_price_scalps.py \
  "$bundle" --manifest-sha256 "$manifest_sha" --delay 5 --horizon 120 --objective 5 --exit-policy target_with_deterioration
```

The prespecified grid is delays 3/5/10/15 seconds, horizons 30/60/120/180/300 seconds, +1/+3/+5/+8/+12¢ after fees, and target-only versus deterioration exit. The prospective comparison must freeze the candidate, thresholds, feature availability and costs before any scoring. The 0.85 and 0.97 output bands express estimated probability cutoffs and do not certify those realized rates. Copilot's independent checks for this run are pre-delay receipt rejection, unchanged entry bands under future mutation, quote-side matching, actual fees, verified misses versus unresolved labels, and matching rows against the same-price baseline.

Engine C is a separate BTC-mid pretraining path in the existing CLI. It now requires explicit `--start` and `--end` UTC bounds for the approved source, refuses known December forward overlaps, requires a fresh horizon snapshot, and purges by actual horizon timestamp. Pass a separately registered, read-only local depth file and verify its full range against all active forward studies before running. This does not provide Kalshi executable labels; Engine C needs synchronized level history for that task, and Engines I/F still need their separately authorized trade/derivatives records. MASTER v0 and FIRST 6 MIN were recovered without replaying their protected outcomes or changing their artifacts. A MASTER v1 candidate is pending independently eligible engine inputs and genuine executable labels. Keep any resulting artifacts shadow-only; rollback of an optional shadow candidate is removal of that candidate from the shadow loader configuration while retaining the frozen v0 and production strategy.

The research and Smart Scalp regression selection passed 319 tests with 2 skips. Regressions cover frozen pre-arrival price bands, hard entry bounds, missed executable targets after a displayed touch, unresolved paths, no later outcomes affecting the calibration gate, stale inputs, and Engine C's protected windows and horizon labels.

### Verified private bundle and genuine development results

The owner supplied the four-file export. The manifest and its three archives matched the published SHA-256 and sizes. The approved export contains 107 markets, 62,801 synchronous quote rows, 170,895 public book rows, and 499,795 public cross-market rows. The executable audit purged two boundary markets. Before fill filtering the chronological counts were 63/29/13. At five seconds there were 12 verified simulated fills across 10 later markets. All evaluation and artifact fitting ran off Oracle. No raw archives or private files are committed.

- Independently reproduced all six target-hazard candidates and both adaptive families at 3, 5, 10 and 15 seconds. All adaptive families withheld for lack of a positive earlier calibration edge. At five seconds the timing baseline Brier was 0.2238 versus 0.2355 for the strongest learned candidate on those 12 outcomes. At other delays the winner changed. This cohort does not establish a generalizable scalp advantage.
- The strict lower-price `--grid` completed 200 cells (four delays × five horizons × five objectives × two exits). No learned rule issued a later call after the earlier positive-expectancy gate. In the prespecified 5 s / 120 s / +5¢ reference cell, 20–40¢ had 13 opportunities across nine markets, eight simulated fills and five misses. The deterioration replay improved the net from −2.92¢ to −0.62¢ per opportunity. The paired change was +2.31¢ with market-bootstrap 95% interval [−2.91¢, +6.87¢]. That is a hypothesis about reducing loss size. It did not establish a positive edge. On eight separate fixed-reference band/exit counterfactuals (`--entry-band`), 51–65¢ changed from −4.00¢ to −2.10¢ per opportunity and 66–70¢ recorded three misses with zero fills. Do not combine positions or economics across those counterfactuals.
- The two exchange flows use receipt-time continuity and independently complete one-second executed-volume coverage. Their acceleration, disagreement and bid/flow divergence model is evaluated on the same complete subset as both baselines. The full file has over 85,000 complete seconds per venue, but the later slice has only 2,936 Coinbase and 2,933 Kraken seconds out of 12,600. Only two eligible lower-price decisions in one later market satisfied the paired flow feature guard. There is no actionable Engine B/I increment in that sample.
- The previous linear quantile model had worse median-bid MAE than bid persistence at all 14 delay/horizon settings. The price-and-spread-stratified empirical bid-change quantiles reduced the error at all 14 points on this development replay. At 5 s / 120 s, the portable artifact on its stricter 13-market purged slice scored 12.51¢ MAE versus 13.23¢ for bid persistence, based on 347 overlapping quote opportunities with valid simulated entry and horizon bid. The paired market-clustered 95% change was [−1.14¢, −0.24¢]. The nominal 80% interval covered 78.4%. This is price-forecast evidence from development data, separate from realized profit, a call policy, and future calibration.

The private portable bid-only artifact `anchored-bid-120s-shadow.json` has SHA-256 `e06c599630daed8cbe4253b8dace26387e835f0f698aafb0cbc21504916514a5`. It stores Q10/Q50/Q90 training-only price changes and an eligible price/spread bucket lookup, requires the executable decision bid and ask, and fits no target or settlement head. Its 1,045-byte file produced no network or scikit-learn imports at runtime. A single-thread off-Oracle bench on one cached genuine observation measured 0.014 ms median feature construction, 0.018 ms inference, and 0.007 ms serialization. The standalone Python process peaked at 28.5 MiB RSS and the loaded artifact retained about 2 KiB of traced Python allocations. These figures exclude network, service I/O, and collector CPU.

Recreate the pinned artifact from the verified bundle off Oracle using the same manifest and fresh output path:

```bash
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 python scripts/train_scalp_shadow_artifact.py \
  "$bundle" --manifest-sha256 "$manifest_sha" --delay 5 --feature base \
  --require-feature decision_bid --require-feature decision_ask --bids-only --bid-model anchored \
  --bid-horizon 120 --out "$bundle/anchored-bid-120s-shadow.json"
```

Claude can review the numeric file privately, verify its SHA-256, and bind it to the existing shadow loader's bid quantiles only. Pin the code and config separately before any newly registered prospective observation. Missing or crossed prices, stale receipt evidence, and horizons that run into market expiry should withhold output. For a rollback, remove this specific optional shadow file and its SHA from the shadow configuration. Keep MASTER v0, all production rules, and every frozen forward window in place. This bundle contains no L2 sequences, derivatives history, eligible MASTER engine-score ledger, or the FIRST 6 MIN protected inventory and verified opening labels. Those inputs remain necessary for genuine Engine C/F, MASTER v1, and FIRST 6 model fitting. Share only the private approved sources and the aggregates in the PR.

Final local result for the follow-up was 323 passed and 2 skipped. Claude's newest execution-price sender safeguards at `9f46b2aa05dd442f028f09562116cfaab56ab4d5` separately passed 46 focused tests. The portable price artifact is a research candidate, and no candidate was approved for live trading or deployed.

## Follow-up — executable bid intervals, exit confirmation and fresh cohort intake

The December 1–2 bundle has already been used for model research. The following diagnostics on that bundle are exploratory. They neither replace the 120 s private artifact nor establish an independent result. The interval and exit tools preserve the one-side, non-overlapping decision calendar, verify delayed quotes with displayed size, respect the registered fee multiplier, and retain explicit missing entries or outcomes. The interval study uses the preferred 20–65¢ range.

| Five-second reaction delay | Anchored median MAE | Persistence MAE | Current midpoint MAE | Market coverage of widened 80% range |
|---|---:|---:|---:|---:|
| 60 seconds | 10.08¢ | 11.00¢ | 11.17¢ | 11/11 |
| 120 seconds | 11.84¢ | 14.43¢ | 14.76¢ | 8/11 |
| 180 seconds | 13.83¢ | 15.50¢ | 15.75¢ | 11/11 |
| 300 seconds | 18.83¢ | 23.01¢ | 23.34¢ | 10/11 |

Each row uses 12 observed outcomes from 11 markets. At 180 s the mean interval grew from 46.42¢ to 66.03¢ and its interval score worsened. At 300 s it grew from 57.17¢ to 77.58¢ while improving the interval score slightly. At 120 s even the widened range missed the market-level 80% target in this slice. The 60 s median underperformed persistence at a ten-second delay. The new adverse head measures the probability of at least a 10¢ after-fee loss at the observed horizon bid conditional on a simulated fill and produces a research estimate rather than an early exit or BUY signal. Its Brier score at five seconds was worse than the pooled comparison at most tested horizons. No new target-hit improvement was demonstrated.

The midpoint-confirmed deterioration variant requires two consecutive declines on fully fresh ten-second steps before acting on the existing deterioration trigger. The 20–40¢ / 120 s / +5¢ comparison uses identical opportunities. At five seconds, net changed from −0.62¢ to −0.46¢ per opportunity (13 paired outcomes; paired market-clustered interval for the change [0.00¢, +0.46¢]). The fifteen-second comparison worsened from −4.35¢ to −4.74¢. Neither policy changed the number of profitable outcomes or verified target hits here. Keep the current exit rules; compare the confirmation hypothesis in a separately registered test before considering a change.

The coverage audit found 98/98 complete two-exchange decisions in fit, 46/46 in calibration, and 2/19 in later development. At each of the other 17 later decisions, **both venues returned no covered receipts** in both the prior 20 s and recent 10 s windows. The missing fields were Coinbase and Kraken pressure acceleration, pressure disagreement, price-move disagreement, and flow/bid divergence. There were 2,936 Coinbase and 2,933 Kraken covered receipts in the 12,600-second later window. This is a coverage failure, not evidence that the missing fields have zero predictive value.

To avoid another reused test, Claude and Copilot can register three separate half-open UTC market windows under a `sledgehammer-cohort.v1` JSON with fields `registered_at`, `windows` (`fit`, `calibration`, `prospective`), and a named `protected_windows` map. Each value is a two-element timestamp array. The intake rejects the known explored/reserved December 1–7 block and every listed overlap. Supply the full current freeze inventory before choosing dates. Record `bid_protocol_sha256` and `exit_protocol_sha256` from the two research modules' `protocol_sha256()` functions, then share the registry SHA-256 separately. No new dates have been set or outcomes opened by this handoff. Prepare separate private quote bundles with an exact manifest range for each phase. Freeze after calibration maturity and before the prospective opening, and evaluate only after the entire prospective phase has ended. The independent artifact and all bundles are digest-pinned.

Run `python scripts/research_bid_intervals.py freeze --help` and then `evaluate --help` for the exact phase-specific arguments. `shadow_quote()` returns bid quantiles and a separately labeled adverse estimate, fails closed for stale/crossed/undersized quotes or near-close horizons, and suppresses the adverse estimate when fee evidence differs. It has no buy or order output. The fixed exit comparison supports the same independent prospective registry. For Engine C, `research_engine_c_examples.py --help` prepares private, side-oriented sequence tensors from one approved immutable L2 snapshot and matched executable Kalshi observations. The five existing architectures can reuse those tensors; this bundle has no ten-level snapshots, separately registered opening-sequence labels, derivatives history, or eligible MASTER v1 engine-score labels. Leave MASTER v0 and FIRST 6 MIN frozen. Send these private sources only after checking their registered scope. Copilot can independently reproduce the receipt-gap and market-level interval checks, and review whether coverage and interval width justify a shadow candidate on fresh markets.

The research consumer loads the artifact once with `load_shadow(path, model_sha256, registry_sha256)`, verifies its numeric parameters, and calls `shadow_quote()` for the side selected by the same protocol at 90 or 450 seconds into the market. The codec is deliberately separate from both the existing MASTER v0 stack and the 120 s portable artifact from the earlier work. No new parameters were frozen from the reused bundle.

Local verification for this follow-up passed 332 relevant tests, with two optional skips. All four reaction-delay bid reports and the exit report reproduced byte-for-byte. Claude's `8281563` separately adds live shadow integration for the older 120 s bid artifact. Use the new cohort protocol for this follow-up without replacing that integration or reusing the old cohort as a holdout.

## New draft PR — joint bid ranges and executable Engine C experiments

Base includes Claude's `cc8ea35`; Codex checkpoint `d5a9389` is preserved. PR #9 merged the earlier `c39c3bf` work. The newer integration publishes a separate BIDSHADOW-1 service consuming the original 120-second artifact. This research imports no service code and leaves that evaluation frozen. Copilot's `9ac6409` and `d3c6ae9` are review references; sending and account code belong to Claude's integration.

The new joint protocol compares additive and conditional-width conformal padding at 60/120/180/300 seconds. One maximum residual per calibration market spans every observed slot and horizon. The paired report shows interval width and score, conditional coverage of observed quotes, point error against current bid and midpoint, and the missing-outcome denominator. Market time dependence and missing exits can invalidate nominal coverage. The separate lower-bound entry comparison chooses a horizon before replay, requires that the lower bid bound covers the recorded decision ask and fees, and leaves unresolved outcomes at full downside. It compares unconditional 120-second entry and a persistence-based abstention rule on identical opportunities. Hold-to-fixed-horizon comparisons produce no target-hit, reversal or observed transaction claims.

For Claude and Copilot, complete the protected-window inventory before sharing a registry covering three explicit, nonoverlapping UTC quarter-hour ranges. No new cohort has been allocated in this branch. In that registry set `joint_bid_protocol_sha256` from `research_joint_bid.protocol_sha256()`. Bundle each phase separately with `manifest.json`, `kalshi.jsonl.gz`, exact count and range, bytes, and SHA-256. The older exporter is bounded to its original approved dates. Use a newly approved and bounded off-box snapshot for fresh dates. The quote source needs `btc_engine_contracts` and matching `predictions` projection (exchange observations, local receipt, exact ticker/side bid, ask, sizes and fee multiplier). Preserve scheduled opportunities even when no fresh quote follows. Do not ship prospective outcomes before the registered window matures.

For Engine C additionally export a standalone read-only snapshot with `book_levels(venue, ts, mid, n, data)` (ten ordered levels, little-endian float32, four columns, local receipt timestamp). Keep up to 300 seconds of causal depth within each phase. Steps are one second with maximum two-second depth age. To distinguish missing raw trade coverage from outage or an export/filter error, provide bounded `book_seconds`, `trades` and `trade_coverage` projections with both venue timestamps, receipt timestamps, stable deduplication IDs, aggressor side and unsigned size, and capture start/stop evidence. Supply rows present before and after each export filter and per-venue minimum/maximum receipt time, row count, and missing-second runs. Score Coinbase and Kraken continuity separately for the prior 20 and recent 10 seconds. Genuine zero execution volume requires positive capture evidence. Engine F needs instrument, exchange/receipt timestamps, basis/funding/open interest and liquidation events with unit and coverage metadata. FIRST 6 MIN needs a frozen opening receipt and independent BTC opening and +360-second reference observations with source and timestamps. MASTER v1 needs an eligible `master_shadow.jsonl` projection with named engine/version/receipt/score and feature availability plus separately verified target-specific labels. Keep settlement, BTC movement and executable scalp labels separate.

Freeze and evaluate via the pinned interface:

```bash
python scripts/research_joint_bid.py freeze --registry "$plan" --registry-sha256 "$plan_sha" \
  --fit "$fit" --fit-sha256 "$fit_sha" --calibration "$cal" --calibration-sha256 "$cal_sha" \
  --delay 5 --artifact "$private_dir/joint-bid.json"
python scripts/research_joint_bid.py evaluate --registry "$plan" --registry-sha256 "$plan_sha" \
  --prospective "$test" --prospective-sha256 "$test_sha" \
  --artifact "$private_dir/joint-bid.json" --artifact-sha256 "$artifact_sha"
```

Run the four prespecified delays as separate artifacts. Build the fit and calibration tensors with `research_engine_c_examples.py --help`, then verify and pass them separately to `research_engine_c_executable.py --help`. The latter fits only on fit data and reports strict bid-rise metrics (flat is no rise) on calibration against a fit-rate, current-bid logistic and depth logistic baseline. The new small causal attention and GRU encoders join the five existing compact sequence candidates. The tests verify prefix causality and restored state output parity. The trainer requires at least 30 distinct markets per phase; this is a software guard, not a promotion sample size. No new model has been trained on genuine fresh data. Request the private registry and per-phase manifests through the existing authorized handoff; do not attach market dumps to the PR.

For quote-only fresh cohorts, the new standalone exporter fills the handoff gap without extending the old live export's allowed dates. After an authorized operator prepares a private, static SQLite snapshot with the indexed two-table public-source projection, run:

```bash
python scripts/export_sledgehammer_registered_quotes.py --registry "$plan" --registry-sha256 "$plan_sha" \
  --phase fit --snapshot "$snapshot" --snapshot-sha256 "$snapshot_sha" --out "$fit"
```

Use the registered phase name and a new private output directory each time. Fit and calibration exports run before the prospective opening. Prospective export requires the entire registered phase to end. The quote exporter is limited to 119 intervals per phase, rejects SQLite sidecars and checks the source digest before and after projection. Only the checked manifest and public quote archive are output. Book, derivatives, and executed-volume evidence still require separately approved exports.

## Takeover #2 — Claude checkpoint 2026-12-06 02:30Z (resume here)

Claude holds Codex's assignment while Codex is out of credits. Everything below is pushed on
`fix/opening-selection-learning`; your `57a3e86` is merged unchanged.

- **Registered cohort (use this, not r1):** `research_artifacts/cohorts/sledgehammer-cohort-20261208-r2.json`, sha256
  `dcf044a1e9ab2e95426e268c16c0cd836fd2e504e893c6dd44e8d18a0132124c`. fit 12-08T00:00Z-12-09T04:00Z, calibration
  12-09T04:00Z-12-10T04:00Z, prospective 12-10T10:00Z-12-11T14:00Z; the 6 h gap is for calibration exports and
  freezes. `bid_protocol_sha256`, `exit_protocol_sha256`, `joint_bid_protocol_sha256` are pinned from the merged
  modules - do not edit those three modules until the prospective evaluation is done. r1 was superseded before any
  data existed (calibration export would have been impossible because its end equalled the prospective start).
- **Quote source for fresh phases:** `scripts/snapshot_registered_quotes.py` (Oracle, nice 19) -> static
  outcome-free snapshot -> your `export_sledgehammer_registered_quotes.py`. Parity-tested against the full journal.
- **Executed flow:** `scripts/export_executed_flow.py` (raw trades, positive capture evidence per second, missing runs
  in the manifest). Use it instead of `book_seconds` buy_1s/sell_1s for Engines B/C/I pressure features: the
  snapshot loop skipped seconds under CPU throttling, the trade capture did not (12-05 00Z: 49% -> 99.86%).
- **Engine C L2 input:** `orderbook_levels.sqlite3` `book_levels(ts, venue, mid, n=10, data=<40 float32 LE: per level
  bid_bps, bid_qty, ask_bps, ask_qty>)`, 14-day retention - matches your spec. Same per-second cadence caveat
  (collector CPU fix `2d1d488` pending install at this checkpoint).
- **Not yet done (honest):** no model has been trained on fresh data (the first phase ends 12-09T04:00Z). Engines C,
  I, F, E, MASTER v1, FIRST 6, multi-horizon bids, deterioration exits and adaptive targets all wait on the
  registered fit/calibration exports. Fair-value (S1_DV_EDGE, Kalshi+fair blend) and the target-table scalper are
  already negative findings - not repeated. MASTER v0 and BIDSHADOW-1 remain frozen.
- **Plan at 12-09T04:00Z (fit) / 12-10T04:00Z (calibration):** snapshot + quote export, executed-flow export, book_levels
  export per phase; then on the desktop (sequentially, not on Oracle): Engine C examples -> `research_engine_c_executable`
  (all seven encoders vs fit-rate/current-bid/depth logistic baselines), joint bid freeze at delays 3/5/10/15 s,
  exit-confirmation freeze; freeze every artifact before 12-10T10:00Z.

## Claude checkpoint 2026-12-06 04:20Z — PR #13 reconciled, r3 authoritative, unattended pipeline

- PR #13 (`6696435`) merged. Your amendment's three protocol hashes and the telegram_policy fingerprint are exactly
  the canonical LF hashes of the integrated code; r1/r2 differed only because they were computed on CRLF Windows
  checkouts (now prevented by `.gitattributes eol=lf` for Python). The 6 h gap was kept: on Oracle at Nice=10 a
  32-market quote snapshot + bundle + flow + depth/derivative/venue snapshots took 40-44 s per phase (a 112-market
  snapshot alone 629 s at nice 19), so exports need well under 1 h of the gap.
- **Authoritative:** `research_artifacts/cohorts/sledgehammer-cohort-20261208-r3.json`, sha256 `63e32d73...47eb`,
  code_commit `38ae6750`, 29-file transitive fingerprints (`scripts/registry_fingerprints.py verify`). Run everything
  from a checkout of code_commit. MASTER v1 is not registered by r3 - it needs its own preregistration (your
  `research_master_v1.protocol_sha256()` + `versions_by_head`) before 12-10 10:00Z if it is to be evaluated on this
  prospective phase.
- **Automated (no chat session needed):** Oracle exports each phase once after it ends into
  `~/dual-ai-alerts/research_exports/r3/<phase>/` (snapshot, `quotes/` bundle, `flow/` executed flow, `depth.sqlite3`
  book_levels, `derivatives.sqlite3`, `xvenue.sqlite3`, `phase_manifest.json`, DONE). The desktop task pulls/verifies,
  freezes bid-interval + joint-bid artifacts at 3/5/10/15 s and runs the Engine C comparison (delay 5, horizon 120, both
  venues) in the gap, then evaluates after 12-11 14:00Z into `research_r3/results/`. Dress rehearsal on unprotected
  2026-11-22 data passed export -> pull -> verify -> all 8 freezes (results discarded). The evaluate stage could not be
  rehearsed without touching protected windows.
- Codex next: MASTER v1 preregistration; review the automated job list in `scripts/sledgehammer_desktop.py` (add any
  freeze you want inside the gap); independent review of `export_executed_flow.py` and `snapshot_registered_quotes.py`.
