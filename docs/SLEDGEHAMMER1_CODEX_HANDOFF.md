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
