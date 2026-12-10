# SLEDGEHAMMER 1 — engine status (persistent; newest first within each engine)

Legend: PLANNED · IMPLEMENTED (code) · TESTS PASSED · SHADOW (installed, no actionable alerts) · PROSPECTIVELY
VALIDATED · APPROVED (owner) · BLOCKED. Research is never reported as installed; installation is never accuracy.

Production baseline at start (2026-12-02 05:20Z): Smart Scalp 8770 `8a40887`, order-book collector `6f7887f`,
8768 `363a4af`. Frozen XEX-TOX prospective test (100 markets from 2026-12-02T03:30Z) untouched.

| Engine | Status | Evidence / next step |
|---|---|---|
| A Chart intelligence | IMPLEMENTED in research: CANDLES (RSI, EMA, MACD, Bollinger) and CHART2 (VWAP deviation, ATR expansion x momentum, trend efficiency/ADX-like, market range position, price-vs-CVD divergence). FROZEN 2026-12-02 16:08Z: XEX-CHART2 300 s p>=0.70, prospective 100 markets from 16:30Z (`research_artifacts/hznp/xex_frozen_chart2.json`) | Train Dec 1 -> validate Dec 2: CHART2 60-66% at ~33% coverage, best 300 s Brier 0.239, calibrated; overall still negative after fees; p>=0.70 slice +0.7c/+1.1c (selection-biased). LIVE SHADOW SCANNER 2 installed 2026-12-02 16:47Z (`dd62219`): same pinned CHART2 model on both contracts, live per-second Coinbase inputs (feature code identical to research, tested); no alerts. |
| B Order book & executed pressure | SHADOW on 8770 since 2026-12-02 05:54Z (`23a9267`): live Coinbase/Kraken walls (displayed resting size) kept apart from executed aggressor buy/sell, one-sided share 60 s / 5 min, from the collector's per-second snapshot. IMPLEMENTED in research (Coinbase+Kraken CVD, depth imbalance, walls, VPIN-style toxicity, Kalshi queue imbalance and microprice) | Toxicity = best candidate (frozen XEX-TOX, prospective test running). Kalshi microprice/queue imbalance: no value. Collector writes per-second rows (WAL, verified). Deeper-book DEPTH2 (30 s depth change, wall depletion, absorption, cancellation proxy) researched: ~51% on Dec 2, no value; refit toxicity weak on Dec 2 (50-54%), frozen XEX-TOX test untouched. |
| C Deep LOB models (TLOB, LiT, DeepLOB, LOBERT) | DATA CAPTURE INSTALLED 2026-12-02 19:08Z (collector `d1a07de`, CI green): per-second 10-level Coinbase/Kraken snapshots in `orderbook_levels.sqlite3` (14 d retention); verified 1 row/s/venue, main rows unaffected, collector 6.9% CPU / 59 MB. Trainer `research_engine_c.py` (DeepLOB-lite, TLOB-lite, causal TCN) ready; LiT/LOBERT assigned to Copilot | Train after ~3 days (~2026-12-05 19:00Z). Synthetic benchmark (980 train samples, 8 epochs, CPU): LiT-lite 20k params 10.5 s 380 MB; LOBERT-lite 19k 42 s 507 MB; TLOB-lite 17k 103 s 528 MB — all recover a planted signal. |
| D Time-series foundation models | TESTED v2 (local CPU, `research_engine_d2.py`): Chronos-2 and TimesFM 2.5 zero-shot on BTC (42 min, 5 s) and on the Kalshi contract mid path; Chronos-Bolt tiny/small and TiRex running | Dec 2: standalone BTC sign 43-47%, TimesFM Kalshi-mid sign 41-47% (below 50%: the models forecast reversion while contract prices trend); Chronos-2 Kalshi-mid 53-54%. Added to BASE or BASE+TOX+CHART2: validation Brier not improved at any horizon. No value so far; next: forecast-vs-momentum disagreement as a reversal feature, fine-tuning only if a zero-shot signal appears. Not installed. |
| E Smart scalping (2–5 min contract price) | Continuous shadow scanner (frozen XEX-TOX) on 8770 since `a9a8042`. Message formats BUY SIGNAL / SELL SIGNAL / FLIP WARNING / CANCELLED implemented and tested, NOT deliverable (absent from delivery kinds; dashboard synthetic preview only). SHADOW: 2–5 min research forecast (bid momentum) on 8770 + one research Telegram per market | Live 4-market test 54–62%; all exit methods negative after fees; toxicity +2.5¢/signal (CI −0.7…+5.3¢) under prospective test. BUY/SELL SIGNAL alerts NOT activated. |
| F Regime & reversal; derivatives data | RESEARCH: REGIME features (mean reversion at range extremes, momentum x volatility regime) 61-62% on Dec 2, negative after fees at 5 s, ~0 at 10 s. COLLECTING since 2026-12-02 05:57Z: `kalshi-derivatives` (public Kraken Futures, Deribit, OKX funding/OI/mark + OKX filled liquidations; WAL; 0.3% CPU, 33 MB). Binance BLOCKED (HTTP 451 restricted location; not circumvented). Kraken funding = relativeFundingRate from `fd02b38` (earlier rows absolute). | Research needs days of data before any feature test. DERIV family implemented (`8f023d0`): basis, basis change, funding, OI x momentum, OKX liquidation imbalance; 13 h of data — evaluate after >= 5 days. |
| G Confidence & uncertainty | PARTIAL: FINAL 5 MIN shows Kalshi-implied separately from measured historical accuracy (n ≥ 30); freshness/liquidity gates on real-position alerts | Calibrated AI confidence not available yet; UQ/ensemble disagreement PLANNED. 2026-12-02 19:00Z live scanner calibration (`research_scanner_calibration.py`): XEX-TOX 91 scored, net -3.6c/signal CI [-10.0c, +2.3c], profitable 49%, higher p was WORSE (0.60-0.65: -6.2c); CHART2 21 scored, -4.5c, 48% profitable. Neither scanner calibrated or profitable live so far. |
| H Final settlement (minute 10) | SHADOW/LIVE research message: Kalshi-mid rule; 10 s window + honest WAIT | FINAL5-M: no method beat the Kalshi price (fresh 98 markets). Live 63/75 earlier; tracking continues. |
| I Cross-exchange discovery | IMPLEMENTED in research (Coinbase/Kraken lead-lag 1 s) | Exchanges lead Kalshi by 1–2 s only (gone by 3 s). Binance spot/futures blocked from the server (451). Verified 2026-12-02: github.com/OffGrid0xDAO/cross-platform-arbitrage exists (empirical analysis of Polymarket/Kalshi/Binance trades; NO license, so no code reuse; claims unverified); arXiv 2607.26245 exists = 'OpenMarket: A Synchronized Polymarket-Binance Dataset…' (dataset paper, not Kalshi, no profit claim; methodology reference only). COLLECTOR INSTALLED 2026-12-02 19:45Z (`kalshi-xvenue`, code `c36f24c`, CI green): OKX spot / Bitstamp / Binance.US public trades, per-second rows in `xvenue/xvenue.sqlite3` (14 d); Bybit 403 and Binance 451 not used. Lead-lag vs Coinbase/Kalshi after >= 2 days. |
| J Anticipatory / contrarian | RESEARCH: exhaustion (move on fading executed volume) + Kalshi lag: 54-57% on Dec 2; no value yet. | Needs better anticipation features. |
| K Last-minute flip | SHADOW flip monitor on 8770 (`23a9267`): final 120 s trailing contract ask/size + Kalshi-implied flip probability (labelled market price). RESEARCH + prospective study FLIP1 (FLIP-G, proxy BRTI) running since 2026-11-30 | 2026-12-02: 174/300 markets; FLIP-G beats constant-rate Brier at all checkpoints but **Kalshi's own trailing-side price is better calibrated at every checkpoint** (significantly at 90 s and 15 s; FLIP1-K, `scripts/research_flip_kalshi_compare.py`); pre-declared economics: few signals, no edge. FLIP WARNING stays shadow. FLIP-K2 (Kalshi trailing mid + FLIP-G + 30 s Coinbase/Kraken flow, train first 60% of 162 FLIP1 markets): validation Brier 0.0606 vs Kalshi mid 0.0601 (CI of difference spans 0) - order flow adds nothing yet; Kalshi price stays the reference. Re-test when FLIP1 completes. |
| Master decision layer | SHADOW RECORDER INSTALLED 2026-12-02 19:37Z (8770 `cfbf1e5`, CI green; includes Copilot stale-quote fix `a5baf2b`): 30 s rows with tox/chart2/mom/flow scores, Kalshi bid/ask/mid only when fresh, agreement/disagreement -> `scalp/master_shadow.jsonl`. `research_master.py` now includes Copilot's calibrated selective stack (train/calibration/test with purge, Platt, disagreement gate, leave-one-engine-out) | Run ablation after >= 2 days of rows (~2026-12-04 20:00Z); Kalshi price remains the baseline. |

## 2026-12-10 01:30Z — OVERNIGHT: DESKTOP READY; 8770 STALL ROOT CAUSE FIXED (RESUME HERE — newest)
- Desktop: Windows NOT restarted (not needed). Probe (wt-pr20, saved handoff/probe-20261210-0110.json): disk 11.9 GB, avail RAM 2.2 GB, commit 33.3/38.0 GB (4.7 GB headroom), READY_FOR_EXISTING_TASK. Sleep=never AC/DC, wake timers on, task WakeToRun, on AC. fit/VERIFIED + 9/9 checksums OK. Engine C (needs ~3.5 GB avail RAM) will likely be MISSED unless apps are closed; diagnostic only.
- 8770 FEED DOWN alerts: 25 since 12-06, every ~3.5 h, recovery growing from 2 s (12-06) to 60-105 s (12-09). NOT caused by the r3 export (fit export ended 04:13:59, alert 04:19:04, same cadence all day).
  - Root cause: unit cgroup MemoryMax=150M; the service needs ~490 MB, so ~333 MB sat in swap (memory.events max 824,982); system time > user time; 78% of CPU periods throttled (CPUQuota=10%). Periodic touches of the growing in-memory caches page in from swap -> multi-minute quote-loop stalls.
  - Separate 00:26-00:32 cluster: `perf OperationalError: database is locked` at 00:20/00:21 (daily 00:20 cron) -> slow_worker drops its ReadOnlyLedger cache -> full history re-parse. Code is frozen until 12-17; left as is.
  - FIX (no restart, no code change, identities unchanged): `sudo systemctl set-property kalshi-smart-scalp.service MemoryMax=768M` at 01:13Z (drop-in /etc/systemd/system.control/.../50-MemoryMax.conf). Rollback: same with 150M. Repo unit updated to match. Verify next expected stall (~02:45Z) is gone/short and BIDSHADOW-2 stays ARMED.
- 8768 RSS 1.03 GB and growing (~90 MB/day since the 12-06 memo install); Oracle still 3.5 GB available. Plan a guarded same-SHA restart or bounded memo after the freezes if growth threatens memory.
- Codex: PR #20 probe (used), branch codex/r3-export-feed-isolation (749d962/e72ae32: exporter CPUWeight/IOWeight + honest self-heal messages) NOT installed tonight: the stall was not export-caused, and the calibration export is <3 h away.

## 2026-12-09 14:50Z — FIT VERIFIED ON DESKTOP; RESOURCE RECOVERY; PRE-RESTART CHECKPOINT
- Desktop pulled and verified the fit export at 14:09:36Z (fit/VERIFIED). Re-checked independently: 9/9 sha256+bytes match phase_manifest.json, DONE marker matches.
- Codex PR #20 (0426dac, branch codex/r3-desktop-resource-recovery) reviewed: read-only probe + optional exact-match task start; 8/8 tests pass; run read-only from worktree wt-pr20 (not merged). Probe before: disk 2.59 GB, avail RAM 0.57 GB, commit 33.6/34.8 GB, BLOCKED (disk, RAM). Sample saved in Claude scratchpad probe-before.json.
- Disk loss accounted: pagefile 24.9 GB on disk (base 17 GB, +7.8), hiberfil 6.7 GB, pending Windows/Office update ~3 GB, iCloud Photos downloads 2.2 GB, app caches ~3.5 GB.
- Owner-authorized: hibernation OFF (powercfg /h off, elevated; reversible with /h on) → C: free 11.23 GB. Owner closing apps and restarting Windows. Pagefile settings untouched; no data deleted.
- Scalp "interruption": a single BrokenPipeError at 10:09Z (HTTP client hung up on 8770 during Oracle paging); smart-scalp/telegram/account up since 12-07 00:35Z, 0 restarts. Oracle 3.3 GB available, no OOM.
- Restart safety: SledgehammerDesktop is a time trigger every 15 min, StartWhenAvailable, Interactive (needs login); state Ready, no python jobs running. Oracle timers are independent. Next deadlines: calibration export 12-10 04:10Z; freezes by 12-10 10:00Z.

## 2026-12-09 04:35Z — FIT EXPORT DONE; DESKTOP PULL BLOCKED BY DISK
- Oracle fit export completed 04:13:59Z (attempt 1): 9 checksummed files (snapshot 71 MB, depth 45 MB, xvenue 12 MB, quotes 9.5 MB, flow 3.6 MB, derivatives 3.8 MB), window 12-08 00:00Z – 12-09 04:00Z, code 38ae675, registry 63e32d73…. Telegram notice dropped once STALE_NOT_SENT and re-queued.
- Desktop REFUSED the pull: `pull fit: insufficient disk for transfer and extracted bundle`. C: free 0.96–2.3 GB (was 15.5 GB on 12-08) because the system-managed pagefile grew to 23.2 GB (base 17 GB): commit 30.6 of 32.4 GB, held by open apps (Edge 33 procs 4.9 GB, Claude, Loom, Slack, Zoom, Word). Free RAM 0.7 GB. The 3 GB disk floor was NOT lowered.
- Nothing large is safely deletable without the owner (archive 8.75 GB is protected). Owner action: close unneeded apps and restart Windows + log back in (pagefile resets; task is Interactive so it needs the login). The pull retries every 15 min automatically. Must be fixed before ~12-10 06:00Z so the 8 freezes can finish by 10:00Z.
- BIDSHADOW-2 ARMED, ledger dir 0700 empty. Oracle 3.7 GB RAM available. No new Codex commits since 12-07.

## 2026-12-08 15:15Z — DAY-2 AFTERNOON CHECK
- Health: 8768/8770 200, 48 GB free by df (ops report 51.6 GB, ~16.6 d), 13:05Z report HEALTHY. Desktop status 4 min old, no errors. Exports timer succeeding every run; r3 fit window (12-08 00:00Z – 12-09 04:00Z) is collecting; first export after 12-09 04:10Z.
- MASTER v1 branch: e4353a0 (includes the E2E rehearsal) hosted tests SUCCESS. Branch is deploy-ready for the 12-11 ~14:30Z – 12-15 08:10Z window.

## 2026-12-08 04:15Z — DAY-2 CHECK
- Health: 8768/8770 200, 53.0 GB free (~16.6 d), 01:05Z report HEALTHY and now correctly "Kalshi OK". Desktop status 5 min old, 15.5 GB disk / 2.6 GB RAM free, no errors. No exports yet (fit due 12-09 04:10Z).
- 8768 day-1 re-measure (20:33Z, same hour as the original): CPU 46.6% (before 66.1, fresh 27.3), processing p50/p95 509/1001 ms (before 598/1998), RSS 845 MB flat since 17:00Z (no leak growth), coverage 100%. Net improvement holds at about half the fresh-process gain. No action.
- MASTER v1 branch: d4b79ea hosted tests SUCCESS (fixes ce63514's single failure). Dispatched exact-SHA run for e4353a0 (adds the E2E rehearsal).
- BIDSHADOW-1 window ended 12-08 00:00Z (evaluation: Codex).

## 2026-12-07 17:30Z — MID-ABSENCE CHECK
- Health 16:54Z: 8768/8770 200, sources fresh, 54.6 GB free (~17 d), only failed unit is retired kalshi-learning.
- Fixed a health-report display bug: a 0 s source age read as falsy, so the report said "Kalshi STALE" while data was fresh. `_age()` helper; deployed to Oracle ops (sha 2e2aca07…, backup `sledgehammer_ops.py.bak-01b9586`); also on the MASTER branch. Monitoring/restart logic was not affected.
- Collector throttling 35–57% is a daily US-hours pattern (62% on 12-06 12Z), coverage stays >99%. Not a regression.
- 8768 at 17:00Z: CPU 51%, processing p50/p95 665/2168 ms, RSS 844 MB (vs 27% / 254/463 ms / 364 MB on a fresh process at 20:30Z). Healthz fine, still below the old 66% CPU. The 20:33Z day-1 re-measure is the like-for-like comparison; no action taken.
- MASTER v1 branch: hosted exact-SHA tests for ce63514 failed 1/2838 (registry path assumed a checkout named `repo`). Fixed in d4b79ea (path from `__file__`).
- Added the hermetic six-head end-to-end rehearsal (`tests/test_master_v1_end_to_end.py`, e4353a0): real desktop scheduler + registered tools under a synthetic clock, features → labels → freeze → evaluate for all 6 heads, timing gates, receipts, idempotent re-tick. Passes. This clears the pre-deploy check.

## 2026-12-07 02:00Z — MASTER v1 AUTOMATION BUILT

- System re-verified at 01:33Z: 8768 and 8770 200, 12/12 sources fresh, 56 GB free, no problems.
- **MASTER v1 automation is READY to deploy, not deployed.** It is on branch `feature/master-v1-automation` (`ce63514`). The deploy window is after the r3 evaluation (2026-12-11 ~14:30Z) and before 12-15 08:10Z; the runbook is in the departure certificate.
  - 26 ops and desktop tests pass. The desktop and Oracle smoke tests verify the registry and f53da14 fingerprints.
  - The r3 rehearsal test is isolated from the MASTER spawn.
  - Still needed before deploy: one hermetic synthetic end-to-end run of the six-head chain (Codex has the synthetic tape machinery).

## 2026-12-07 01:15Z — DEPARTURE LOCKDOWN

- **Certificate:** `docs/SLEDGEHAMMER1_DEPARTURE_CERTIFICATE.md` has the verified state and every job as SCHEDULED, RUNNING, READY, BLOCKED or PROPOSED.
- **Codex PR #17** (`9e74a4c`) merged on the dev branch. Its 8768 cache scoping (`436cb16`) is not installed, because it changes outputs. The installed ebc02cd has verified parity and one journal per process.
- **BIDSHADOW-2 risk measured on Oracle** with the installed recorder: step p99 30 ms, max 68 ms over 3,600 steps, no lock contention (single writer).
  - Containment is deployed in the ops monitor (`01b9586`, sha `bab44df8…`). During the study window, if 8770 state is stale for more than 30 s on 2 ticks, the ledger dir goes read-only. The hook then stops after 5 errors (3 ms each) with the ledger preserved.
- **MASTER v1 ADOPTED:** `research_artifacts/cohorts/MASTER_V1_ADOPTED.txt`, a078c34 amendment, sha `8ec8e06a…`. Identity verifier: RECORDER_MATCH_ONLY; 24/24 fingerprints; 3/3 protocol hashes. Its automation is BLOCKED until built (due before 2026-12-15 08:10Z).
- **Engine C floor headroom raised to 2.0×**, about 3.5 GB at r3 scale. Codex measured the Linux full-scale run at 1.44 GiB; the freezes still run first.

## 2026-12-06 20:35Z — 8768 CPU REPAIR INSTALLED; ENGINE C MEASURED; PR #16 MERGED

**8770 installed 2026-12-07 00:46Z: `c41eddd`** (its staged files are byte-identical to a078c34).
- **The scheduled run failed to start:** at 00:20Z the unit failed with 209/STDOUT because systemd's `append:` output path into /home failed. The unit now redirects its own output. I started it manually at 00:35Z with the same gates: CI green, no open position, minute 3–7, soak and rollback.
- **Verified after install:**
  - BIDSHADOW-2 is ARMED for 12-12 00:00Z – 12-14 00:00Z. Its ledger dir is empty and 0700 (no observations before the start). BIDSHADOW-1 is still recording.
  - MASTER versions: tox `02df9a18…`, chart2 `22f6b5a2…`, **mom `847121ae2b8e…`**, flow `2cef208b…`.
  - Fresh rows carry `quote_received_at`, displayed bid/ask sizes and per-engine receipt times.
  - Mode PAPER/SHADOW, live trading disabled, no BUY kinds enabled.
- **MASTER v1 registration matching the installed identities:** `research_artifacts/cohorts/master-v1-executable-20261214-proposal-a078c34.json` (sha `8ec8e06a…`). Codex's original (D = `1a1a20a5…`) no longer matches the running recorder.
- **8770 code is frozen until 2026-12-17 18:00Z.**

**8768 now runs `ebc02cd`**, from branch `perf/8768-readiness-memo`: the running build 363a4af plus only the exact-parity memoization. It is not the fix-branch tip, whose 8768 source has about 870 more lines of unreviewed changes.
- **Evidence before install:**
  - Full `learning_readiness` parity on the live journal is identical: once against the fix-branch code, and again against the exact staged root. CPU per run went from 6.97 s to 0.125 s once warm. `dataset_coverage` is identical on 1,963 rows.
  - The exact-SHA hosted test job passed (workflow_dispatch run 47694546600; the production job was skipped).
- **Install:** `deploy/oracle/upgrade_8768_cpu_memo.sh` (switch with opening-window guard, 3× readiness, rollback on failure; then 10-min before/after with automatic rollback on regression). INSTALL_OK at 20:31Z.

| Metric | Before (363a4af, up 6.7 days) | After (ebc02cd, fresh) |
|---|---|---|
| CPU | 66.1% | 27.3% |
| Processing p50 / p95 | 598 / 1,998 ms | 254 / 463 ms |
| /healthz p95 | 74 ms | 21 ms |
| RSS | 1,438 MB | 364 MB |
| Collector coverage | 100% | 99.9% |

- Oracle load average fell from about 3.5 to 0.8.
- **Caveat:** part of this is a fresh-process effect. A one-shot re-measure runs at 2026-12-07 20:33Z (`ops/perf8768/day1.json`, transient timer `sledgehammer-8768-day1`).
- **Unchanged:** model_id b50b9dc30f6d664c, model file sha 934d490a…, the same opening artifact, threshold 0.55 and port 8768.
- **Manual rollback:** `~/.kalshi-deploy/preview-8768/rollback.sh` (exact 363a4af launch).
- **Memoization memory bound:** about one small tuple per official outcome (~2,000 now; capped at 200,000 entries). Chronology: the only asof-dependent test is re-checked on every hit (tested forward and backward in time).

**Engine C, measured** on the desktop with the pinned compare, torch CPU and the registered tensor shape:

| Examples (fit/calibration) | Peak commit | Working set | Time |
|---|---|---|---|
| 1,500/1,250 | 1,357 MB | 1,033 MB | 204 s |
| 3,000/2,500 | 1,486 MB | 1,138 MB | 437 s |

- The extrapolated full r3 scale is about 1.75 GB commit and about 15 min per venue.
- The fixed 4 GB gate is replaced by a size-aware floor: 1.5 × (1.23 GB + 2.35 × actual raw tensor bytes), about 2.6 GB at r3 scale. It is capped at 4 GB; unreadable inputs keep 4 GB.
- The registered method is unchanged. Freezes still run first with their 0.6 GB floor, so Engine C can never delay them.

**PR #16 (`6e88847`) merged** as research only: the compact causal TCN and gated GRU joint 10/50/90% bid quantiles at 60/120/180/300 s, and the liquidity-deterioration confirmation experiment. Its 9 tests pass with torch. It is not wired to r3, the scheduler, 8770 or Telegram. It needs its own pre-data registry before any private export.

## 2026-12-06 18:55Z — MAXIMUM READINESS SPRINT

**Verified live (17:56–18:50Z, not carried over):**
- **Oracle:** 53 GiB / 57 GB free; RAM 3.1 GB available; swap 1.3 GB used.
  - 8768 uses about 75% of the single core; 8768 /readyz answers 200 in 38 ms.
  - All 11 kalshi services are active. The only failed unit is the retired `kalshi-learning.service` (failed Nov 12, timer disabled).
- **Data:** 12/12 sources are fresh (ages 0–3 s). 12 h coverage is coinbase 99.9% and kraken 99.9%.
- **Collector throttling:** 12.2% overall, but 30–62% in ticks between 12:35 and 15:35Z. Coverage held at 99.9%.
- **Telegram:**
  - WATCHDOG notices are SENT, including the 13:05Z health report.
  - Real-account REAL_FILL and REAL_CLOSED were sent on Dec 5 at 23:11Z.
  - Paper BUY, HOLD and EXIT and the paper-book risk warnings stay KIND_DISABLED. The experimental BUY alerts are still paused.
- **Desktop:**
  - The `SledgehammerDesktop` task runs every 15 min (PT15M) with WakeToRun and StartWhenAvailable, ignores battery, and has sleep disabled. It needs the owner logged in; the desktop-silent alert covers that case.
  - C: has 11.9 GB free; available RAM is 1.4–1.6 GB (Edge is the largest user).

**Integrated: Codex PR #15** (`9e45533` → merge `5af7c5f`, CI green). It adds:
- Desktop: completion receipts, the Windows file lock, bounded spooled pulls and full re-verification.
- Oracle completion-marker checks, 1,024-row batched table copies and the 7-day source-retention guard.
- Causal pressure features, a streamed Engine C trainer, the MASTER feature packets and the BIDSHADOW-2 evaluator.

My fixes on top:
- **Ops:** the new export alerts are rate-limited by `notify_once`; they would otherwise repeat every 15 min. Storage owner-actions now name journal retention. Deployed to Oracle as sha `08223dd2…`.
- **Desktop RAM floors** from measured need: a pinned-r3 freeze peaks at 34 MB working set (32 markets).
  - Freezes and evaluations now need 0.6 GB; Engine C comparison keeps its 4 GB gate.
  - With the old 1.5 GB floor, the real freezes would have WAITED at the 1.41 GB the desktop had.
- **Desktop warnings:** one low-resource notice per 6 h instead of one per job.

**Verified on real Windows and Oracle (rehearsal registry, synthetic-eligible Nov 22 data, no owner notices):**
- A concurrent second tick exits on the lock (0.5 s).
- All 8 freezes write receipts.
- After state loss, results are recovered from receipts.
- A tampered artifact goes FAILED_FINAL and is preserved; a corrupted export file is refused.
- A real ssh/du/tar/head pull of two phases from Oracle took 18 s, and all 8 freezes then ran at 1.41 GB available.
- The pinned 38ae675 scripts print exactly the statuses the desktop expects (SHADOW_FROZEN, PROSPECTIVE_EVALUATED, EXAMPLES_WRITTEN or NO_ELIGIBLE_EXAMPLES, DEVELOPMENT_CALIBRATION_DIAGNOSTIC).
- Real phase size estimate: depth about 40 MB, xvenue about 18 MB, snapshot about 70 MB, so far below the 1 GiB transfer cap.

**BIDSHADOW-2 hook** (`a078c34`):
- `start_bidshadow2()` arms the registered adapter and fails closed. Five consecutive step errors stop it. Status appears under `bid_shadow2`.
- The installer stages `scalp_bidshadow_v2.py`, `scalp_bidshadow_study.py` and the registration JSON.
- Dry run on Oracle with the real artifact and files: ARMED, window 12-12 00:00Z to 12-14 00:00Z, no ledger before the start.

**Scheduled 8770 install (2026-12-07 00:20Z):**
- Candidates, in order:
  1. The branch tip, if its staged 8770 files are byte-identical to a078c34.
  2. a078c34 itself.
  3. 81635c5 (provenance only).
- The CI gate is CI success plus a Deploy test run that succeeded or was cancelled by a later push.
- **Identity effect:** the MASTER "mom" identity hashes `smart_scalp_service.py`, so a078c34 runs `mom:847121ae2b8ee1d38cd6d38efd955390cd7ad2c5ff698ea4c91bdcbc7be34c0f`.
  - tox, chart2 and flow are unchanged; Oracle dry run: `engine_versions()`.
  - The amendment `research_artifacts/cohorts/master-v1-executable-20261214-proposal-a078c34.json` (sha `8ec8e06a…`) changes only engine D. Its windows (fit 12-14 04:00Z) are unchanged.
  - Adopt the amendment only if a078c34-equivalent code installs; if 81635c5 installs, use Codex's original.
- **Code freeze:** `smart_scalp_service.py` and `scalp_master.py` must not change on 8770 until 2026-12-17 18:00Z (MASTER v1 prospective end) without voiding engine D.

**8768 CPU** (build-matched py-spy, 120 s, non-blocking, live pid on `363a4af`):
- Hotspots:
  - 60 s learning-readiness job: about 19% of samples (it re-reads and re-parses every ~31 KB opening payload).
  - Order-flow snapshots (`Flow.snapshot` and `flow_metrics` scans over all trades): about 14%.
  - Multi-asset `asset_of` regexes: about 5.5%.
- Fixes (exact parity):
  - Per-row memo of `_assess_opening` and of the opening direction/fallback flags. Rows are immutable by trigger; the only asof-dependent test is re-checked on every hit.
  - One precompiled alternation per asset, plus an lru_cache.
- Live-journal parity (read-only, nice 19): `dataset_coverage` matches exactly (1,963 rows). CPU per call went from 4.14 s to 0.066 s warm; readiness 6.4 s cold, 0.13 s warm.
- The flow scans were not changed: exact parity would depend on trade-time ordering, which isn't guaranteed.
- Installing the 8768 change is a separate guarded upgrade with parity checks. It is not scheduled.

**Open items at the end of the sprint (19:00Z):**
- **Full `learning_readiness` parity, old 363a4af vs new:** still running detached on Oracle. The result will be in `/tmp/sledgehammer-ops-par3/RESULT.json` (fields `parity` and `diff_keys`). The `dataset_coverage` component already matches exactly. Read that file before any 8768 upgrade.
- **Engine C at r3 scale:** a synthetic memory probe of the pinned compare (6,000/5,000 × 100 × 10 × 5, torch CPU) ran about 11 CPU-min on the desktop. Claude Code stopped it during critical desktop memory pressure (about 1.2 GB free), so no peak was recorded.
  - Practical conclusion: with today's desktop load, the r3 Engine C comparison will not run. Its 4 GB gate correctly holds it, and it will be recorded as MISSED at Dec 10 10:00Z. It is a calibration diagnostic only and does not affect the bid/joint freezes.
  - Codex is asked to measure the peak on Linux. Freeing desktop RAM (closing Edge/Word) is the owner's call.

**Production opening accuracy (journal readiness, past official outcomes):** 448/829 = 54.0% (Wilson 50.6–57.4%) on directional openings. This is the live model's real record and is far from 85%.

**Engines A–K and MASTER, as observed 2026-12-06.** "Training" means a real scheduled fit on eligible data, not code that exists.

| Engine | Collecting | Features | Shadow predictions | Training | Validated | Blocker / next |
|---|---|---|---|---|---|---|
| A Chart | yes (Coinbase per-second) | yes (CHART2) | yes: XEX-CHART2 scanner on 8770 and in MASTER rows | no | no: live scanner −4.5c/signal, 48% profitable | MASTER v1 (Dec 14) tests its contribution |
| B Executed pressure / CVD / book | yes (99.9% of seconds) | yes: flow export, Codex causal pressure | yes: XEX-TOX scanner, flow60 | no | no: live −3.6c/signal | needs a fresh registered causal-pressure study (Codex) |
| C Neural order book | yes (10-level depth since Dec 2) | scheduled: r3 examples in the Dec 10 gap | no | scheduled: r3 calibration diagnostic (Dec 10 04:00–10:00Z, desktop) | no | torch interpreter fixed today; 4 GB gate vs ~1.4 GB available, peak being measured |
| D Time series | yes | mom baseline | yes: mom score in MASTER rows | no | no: zero-shot models showed no value | none |
| E Scalp entry/exit | yes (Kalshi quotes) | yes | yes: target scalper paper, BIDSHADOW-1 | **scheduled automatically:** r3 bid/joint freezes Dec 10 04:00–10:00Z, evaluation after Dec 11 14:00Z | no: old 40.9% profitable, negative after fees | r3 fit window opens Dec 8 00:00Z |
| F Derivatives | yes (fresh) | research family only | no | no | no | included in r3 exports; needs its own registered study |
| G Calibration | — | conformal pads inside the r3 bid models | — | inside r3 | no | r3 evaluation reports interval coverage |
| H Settlement | yes (official outcomes) | yes | **production:** 8768 opening model b50b9dc, threshold 0.55 | no (frozen model) | 54.0% directional (448/829, 95% CI 50.6–57.4%) | far from 85% |
| I Cross-exchange | yes (xvenue + Coinbase/Kraken) | yes | yes: flow score in MASTER rows | no | earlier 1–2 s lead-lag rejected | MASTER v1 and the causal-pressure study |
| J Anticipatory | shared feeds | research candidates | no | no | no | no registered study yet |
| K Late reversal | yes | yes | yes: flip monitor on 8770 | no | FLIP1: Kalshi price better calibrated, no edge | none |
| MASTER | yes: 30 s rows | yes | v0 shadow (prospective sealed until Dec 7 00:00Z) | v1: Dec 14 proposal (6 executable heads) | no | v0 prospective scoring after Dec 7 (Codex); v1 adoption after install verification |

## 2026-12-06 05:50Z — STORAGE RECOVERED (owner-authorized retired-DB removal)

- Owner cannot use the Oracle Cloud console (permanent): SSH-only remedies.
- Retired `kalshi-ai-trading-bot/data/signals_monitor.db` removed after every check passed (full source re-hash 05:23Z
  = archived `a2b2e0f1...6178`; archive `80f42c71...5504`; two full decompression verifications; WAL 0 bytes; no handles;
  no active dependants). Retired `kalshi-learning.timer` disabled (it would have copied the file after a reboot).
  Free 14.39 -> **58.43 GB (+44.04 GB)**. All services active, 8768/8770 APIs 200, 12/12 sources fresh, Telegram recovery
  notice SENT. Desktop archive set read-only. Details: `docs/SLEDGEHAMMER1_STORAGE_PLAN.md` ("EXECUTED").
- Runway ~25 days at ~2.0-2.5 GB/day. `predictions` payloads (~31 KB/row) are ~29 GB of the journal: journal retention
  (archive-then-slim/delete > 60 days, after an 8768 read-path review + owner authorization) needed before ~Dec 20.
- Ops monitor `c69593c` deployed (CI + Deploy green): growth history resets after authorized cleanups; one-time state fix
  dropped pre-deletion samples (backup `ops_state.json.bak-20261206`).
- DJ can submit ROAD TO EIGHTY-FIVE from any agent session: everything above runs through SSH, GitHub and the installed
  timers; no console step exists anywhere in the workflow.

## 2026-12-06 04:50Z — final readiness before owner absence

- **Codex PR #14 (`9137409`) + Copilot recovery doc merged** (`44c3610`). Its `research_registered_runner.py` is a second
  scheduler for a Linux off-box worker that does not exist; NOT scheduled (one coordinated workflow = the installed Oracle
  timers + desktop task). Its exporter/snapshot hardening is on the branch, but r3 runs the pinned `38ae6750` code exactly as
  registered (Codex agrees: later integrity changes need a new registration). Local: 59 relevant tests pass; 2 are Windows-only
  (`fcntl`, POSIX directory mode) - hosted CI decides.
- **Scheduled guarded 8770 install** `sledgehammer-8770-prov.timer` 2026-12-07 00:20Z: MASTER recorder provenance (exact engine
  identities, receipts, sizes). Accepts c2eeae9 or 81635c5 (identical 8770 files), needs CI + Deploy green, minute 3-7, no open
  position (waits), deadline 12-07 23:00Z, auto-rollback, Telegram result. BIDSHADOW-1 loses in-flight predictions at that
  restart (`lost_restart`, scoring rule unchanged).
- **BIDSHADOW-2 registered** `research_artifacts/bidshadow2/bidshadow2-study-20261212.json` sha256 `f758b867...a07e`:
  2026-12-12 00:00Z - 12-14 00:00Z, shadow only, artifact `e06c5996...`, code digests pinned, validated by Codex's
  `RegisteredBidShadow` (clock/protected/code/artifact). Activation hook on 8770 still needs review + install before 12-12.
- **MASTER v1: NOT registered** (see `docs/SLEDGEHAMMER1_MASTER_V1_REGISTRATION_DRAFT.md`): needs a feature-packet exporter and a
  registry frozen before 12-08 00:00Z, else the next cohort.
- **Storage:** see the plan update (projection: full ~Dec 11 late - Dec 12 without owner action; option A boot volume 200 GB
  steps; option B retired DB). Export free-space floor lowered to 1 GB.
- **Health 04:36Z:** collector rows since the 02:45Z fix 99.96% both venues; ops ticks clean (no problems); throttling ~10%;
  desktop task reporting every 15 min (disk 12.8 GB, memory 3.2 GB free). New tests: desktop-silent, self-heal limit, desktop
  failure/missed-freeze/low-resource reporting.

## 2026-12-06 04:00Z — UNATTENDED OPERATION (owner away to Dec 11), authoritative registry r3

**Authoritative registry r3** `research_artifacts/cohorts/sledgehammer-cohort-20261208-r3.json`, sha256
`63e32d7379bb0cf06b84f7f4bbba5b7c114e656d98995b073211ee7668ef47eb`, code_commit `38ae6750`. Windows = r2 (fit 12-08
00:00-12-09 04:00Z, calibration -12-10 04:00Z, export/freeze gap -10:00Z, prospective -12-11 14:00Z). Reconciliation
with Codex PR #13 (merged): r1/r2 protocol hashes were computed on CRLF Windows checkouts; the canonical LF hashes equal
Codex's amendment values exactly (code never drifted). Codex's 4 h gap was not adopted; the 6 h gap is kept (Oracle
timing below). r3 also pins `telegram_policy` and a 29-file transitive import closure (`scripts/registry_fingerprints.py
verify`); all research runs from a checkout of code_commit. Python sources now `eol=lf` (`.gitattributes`).
Originals r1, r2 and the Codex amendment are kept unchanged and marked superseded (`AUTHORITATIVE.txt`).

**Installed unattended workflows**
- Oracle `kalshi-sledgehammer-ops.timer` -> `~/dual-ai-alerts/ops/sledgehammer_ops.py tick` (8x/hour, outside opening
  windows): storage levels 20/15/10/5 GB with one Telegram notice per change (1 GB hysteresis, 12 h reminder at
  CRITICAL+), BLOCK flag at 10 GB, only `/tmp/sledgehammer-ops-*` scratch auto-removed; freshness of 12 sources with
  bounded self-healing restarts (3 per unit per 6 h, >= 15 min apart, then alert); CPU throttling, lock bursts, low
  memory; desktop status forwarding + desktop-silent alert; health report 01:00 and 13:00 UTC. Telegram = kind
  WATCHDOG through the 8770 outbox (WATCHDOG added to telegram.json kinds; backup `telegram.json.bak-20261206T033716Z`;
  PRED_BUY still absent). Log `ops/ops_events.log`, state `ops/ops_state.json`.
- Oracle `kalshi-sledgehammer-exports.timer` -> `sledgehammer_ops.py exports` (every 15 min at :11/:26/:41/:56):
  exports each r3 phase once after it ends (fit from 12-09 04:10Z, calibration 12-10 04:10Z-10:00Z, prospective from
  12-11 14:10Z) to `~/dual-ai-alerts/research_exports/r3/<phase>/` with a phase manifest + DONE digest. Nice=10 (nice 19
  starved the snapshot to <1% CPU).
- Desktop Task Scheduler `SledgehammerDesktop` (every 15 min, pythonw, user logged on) ->
  `repo/scripts/sledgehammer_desktop.py tick`: pull + verify phases into `C:\Users\dj_he\kalshi-bot-dev\research_r3\`,
  freezes in the gap (bid intervals + joint bid at 3/5/10/15 s; Engine C examples + comparison), evaluations after
  the prospective phase, `results/summary.json`; status pushed to Oracle every run.

**Verified:** ops tick 0.4 s, all 12 sources fresh, CRITICAL storage notice and a health report delivered by
Telegram (SENT); registry fetch + fingerprint verification on Oracle; desktop task ran (result 0) and its status
reached Oracle. Dress rehearsal (separate rehearsal-only registry on unprotected 2026-11-27 data, results discarded)
in progress - see below.

**Storage:** see `docs/SLEDGEHAMMER1_STORAGE_PLAN.md` (owner approval needed; nothing deleted). 13.6-14.7 GB free,
journal ~2 GB/day, 10 GB installer gate in ~2 days.

## 2026-12-06 02:50Z — CODEX TAKEOVER #2: integrations, fresh cohort registered, executed-flow exporter, collector CPU

Claude temporarily owns Codex's research/training assignment again (Codex out of credits). Codex resumes from this
section plus `SLEDGEHAMMER1_CODEX_HANDOFF.md` "Takeover #2".

**Integrated (branch fix/opening-selection-learning):** Codex `57a3e86` (joint bid ranges, executable Engine C
encoders, registered-quote exporter, cohort intake); Copilot `8db9950` (BIDSHADOW-2 durable recorder prototype - NOT
wired into any service; separate future study), `361fa9c` (bounded cross-exchange source/export diagnostic),
`7856bf4` (8768 history benchmark + parity tests). Local: 48 relevant tests passed / 4 skipped (the 8768 history tests
need the Unix `resource` module; hosted CI runs them).

**Fresh cohort REGISTERED before any data exists** — `research_artifacts/cohorts/sledgehammer-cohort-20261208-r2.json`,
sha256 `dcf044a1e9ab2e95426e268c16c0cd836fd2e504e893c6dd44e8d18a0132124c` (validated by
`research_sledgehammer_cohort.registry`; byte-exact via `.gitattributes -text`):
fit 2026-12-08T00:00Z-12-09T04:00Z (112 markets) · calibration 12-09T04:00Z-12-10T04:00Z (96) · export/freeze gap
12-10T04:00Z-10:00Z · prospective 12-10T10:00Z-12-11T14:00Z (112). Protected inventory listed (Dec 1-7 explored,
FLIP1, XEX-TOX, XEX-CHART2, Dec 3-4 forward, MASTER v0, BIDSHADOW-1 to Dec 8 00:00Z). Bid/exit/joint protocol digests
pinned - DO NOT edit `research_bid_intervals.py`, `research_exit_confirmation.py`, `research_joint_bid.py` before the
evaluation or the pinned digests stop matching. r1 (`3abd6f12...`) superseded before any data existed: its calibration
end equalled the prospective start, so the calibration export was impossible.
Schedule: fit exports after 12-09T04:00Z; calibration exports + ALL freezes 12-10T04:00-10:00Z; prospective
exports/evaluation only after 12-11T14:00Z. Raw trades are kept 7 days (`TRADE_RETENTION_DAYS`) -> export by 12-18.

**Executed-flow exporter (P2) — DONE:** `scripts/export_executed_flow.py` rebuilds per-second Coinbase/Kraken buy/sell,
counts, large-trade volume, VWAP, CVD (per unbroken segment) and max event lag from the raw `trades` table, bucketed by
local receipt time. A second is emitted only with positive capture evidence (inside a trade_coverage interval AND a
live snapshot row with trade_cov_s >= 1 within 3 s after); genuine zeros kept; gaps listed as missing runs; nothing
filled. Oracle run (nice 19): 16 s per hour, ~100k Coinbase trades/h. Starved hour 2026-12-05 00Z: book_seconds 49%
-> executed flow 99.86% covered on both venues. Last full hour: 99.89% / 99.94%.

**Quote snapshot builder:** `scripts/snapshot_registered_quotes.py` copies one ended phase from the live journal
(`~/kalshi-preview-upgrade/logs/upgraded-live-8768.db`, 61 GB; indexed lookups only, verified with EXPLAIN) into a
static, sidecar-free, outcome-free projection that Codex's `export_sledgehammer_registered_quotes.py` consumes. Test:
exporter output from the snapshot is identical to the output from the full journal.

**Collector skipped seconds — ROOT CAUSE:** low-coverage hours (e.g. 12-05 00Z 49%) show almost every loop at a 2 s
cadence (overrun, no outages). `kalshi-orderbook` has `CPUQuota=15%`, `Nice=10` on a 1-vCPU host: cgroup cpu.stat over
30 s = 11.3% average use but throttled in 157/300 periods (9.8 s throttled); schedstat run-queue wait 12.1 s/30 s.
The burst was `depth_view` sorting the full Coinbase level2 book three times per second (synthetic 30k levels:
118.7 ms/call). Fix `2d1d488`: bounded heap top-N + band pre-filter, exact output parity (verbatim old implementation in
`tests/test_orderbook_live_parity.py`), 118.7 -> 19.1 ms. The quota/nice safeguards are unchanged. The installer previously copied only orderbook_service.py (library fixes never reached Oracle) - fixed in `b00f079`. INSTALLED 2026-12-06 02:45Z (`b00f079`, hosted CI green, INSTALL_OK, WAL, backups `*.prev-20261206T024520Z`). Measured 120 s before -> after: CPU 10.5% -> 4.6%, throttled periods 47% -> 5%, throttled time 30.7 s -> 0.8 s; 140/140 rows per venue in the first 140 s, 0 errors.

**Archive — VERIFIED:** `ARCHIVE_VERIFIED src=kalshi-ai-trading-bot/data/signals_monitor.db size=44042100736
archive_bytes=9398986857 source_sha256=a2b2e0f1...6178` (full decompression + SHA-256 equal to the server-side source
hash). Desktop copy: `archive/signals_monitor_20261205/`. Original NOT deleted; separate owner approval required.
Oracle disk: 133 G, 14 G free (90%); the live 8768 journal grows ~1.5 GB/day -> roughly 9 days of headroom.

## 2026-12-06 00:30Z — data bottleneck root cause, collector watchdog, delivery evidence gate

**Cross-exchange coverage (Codex: 17/19 later decisions without receipts) — ROOT CAUSE CONFIRMED.** Bundle books.csv:
both venues have ONE simultaneous hole 2026-12-01 23:19:45 -> 2026-12-02 02:36:32Z (11,807 s) plus 156 s at 02:49Z;
fit/calibration hours are ~98% covered. Oracle journal: kalshi-orderbook crash-looped on `sqlite3.OperationalError:
database is locked` at `db.commit()` (restart counter 58 at 23:19Z); the process started 23:20:11 stayed ACTIVE but
wrote nothing for 3 h 16 min until a manual restart at 02:36:29. Not export, symbol mapping, clock or feature-window
logic. The lock path is fixed since 56b06c4 (installed 2026-12-02 19:08Z; 0 lock crashes, 0 restarts since). Added a
writer-heartbeat watchdog thread (exit after 120 s without a tick) - `505f5cc`, collector install pending CI.
**Ongoing defect:** per-second row coverage 2026-12-02 12Z -> now varies 49-100% by 3-hour block (24 h: Coinbase
83.9%, Kraken 84.0%; every row LIVE; gaps > 30 s: 2 / 0). Low blocks coincide with Oracle CPU starvation (e.g. Dec 5
00-03Z 49% while the old 8770 build was GIL-starved, back to 97.6% after b6db5e2). The writer (nice 10) skips seconds;
raw trades are still captured (trades table + trade_coverage START/END), so a trades-derived per-second executed-flow
export with explicit WS-coverage intervals can recover executed pressure WITHOUT forward-fill (zero only inside a
covered interval). Monitoring: `scripts/data_quality_report.py` (read-only, ~18 s for 24 h on Oracle).

**Delivery evidence gate:** Copilot d3c6ae9 cherry-picked (delivery re-check of < 20c and 66-70c +3c net) and
tightened: `telegram_policy.SCALP_VALIDATED_HIGH_BAND = False` -> 66-70c BUYs are never delivered without validated
after-fee expectancy (policy + sender); shadow still records them. BUY delivery remains PAUSED regardless.

**Merged:** Codex d5a9389 (cohort registry intake, bid intervals, exit confirmation, Engine C examples, flow coverage
audit - research only). Copilot 4425885 (8768 market-history streamed summary + bounded coverage) with an exact-parity
fix for stored RECORDED opening status; NOT installed on 8768 (8768 runs 363a4af; its upgrade path needs a separate
review - model b50b9dc30f6d664c / 0.55 / port preserved).

**BIDSHADOW-1 scoring rule (clarification, no code/artifact change):** pending labels are memory-only, so a service
restart drops in-flight outcomes (restart timing is independent of future bids: smaller sample, not biased) and a
restart inside the same 30 s slot can write a second prediction. Score: dedupe on (ticker, side, int(d // 30)) keeping
the FIRST prediction; predictions without an outcome record are `lost_restart` and excluded from MAE, reported as a
count. A durable recorder belongs to a separately versioned BIDSHADOW-2.

## 2026-12-05 22:30Z — integration of Codex PR #9 + Copilot f5a0906; BIDSHADOW-1 registered

- Merged Codex `c39c3bf` (research tooling + anchored bid artifact trainer; no live-service change).
- Copilot `f5a0906`: sklearn import deferral taken; its MASTER_V0_PATH change would have BROKEN Oracle (the installer
  stages `scalp_code/scripts/master_v0.json`; there is no research_artifacts/ on the server) -> resolved as "next to the
  module first, repository research_artifacts/master second", same SHA pin; regression test for both layouts.
- Codex artifact `anchored-bid-120s-shadow.json` independently REPRODUCED from the verified bundle on the desktop:
  SHA-256 e06c599630daed8cbe4253b8dace26387e835f0f698aafb0cbc21504916514a5, 1,045 bytes (matches Codex). Private: kept
  out of git, placed at `~/dual-ai-alerts/scalp/models/` on Oracle (installs never touch scalp/).
- Live consumer `scripts/scalp_bidshadow.py` (no numpy/research imports; exact parity with
  `scalp_shadow_artifact.bid_predictor` tested on a price grid; label = research_contract_price.execution_outcome
  receipt windows at delay 5 s / horizon 120 s). Output `scalp/bid_shadow.jsonl` (prediction + outcome records,
  200 MB cap). Never feeds Telegram, decisions or the target scalper.

**BIDSHADOW-1 prospective registration (frozen before activation, 2026-12-05 22:30Z):** artifact sha e06c5996...,
consumer code at the release commit that installs it. Window: first prediction after that install through
2026-12-08 00:00Z (UTC). Primary metric: Q50 MAE vs bid persistence (decision bid) on `observed` outcomes, paired,
market-clustered 95% bootstrap CI; secondary: Q10-Q90 coverage (nominal 80%), counts of missed_entry / unobserved.
Success = upper CI bound of (MAE_model - MAE_persistence) < 0. No tuning, re-fitting or threshold changes during the
window. A pass would establish a PRICE-FORECAST improvement only; it is not a BUY strategy and cannot by itself enable
Telegram BUYs.

## 2026-12-05 20:45Z update

- 8770 `9f46b2a` INSTALLED (CI GREEN 20:33Z, first-report gate + soak passed, previous 117bfb7 backed up).
  Live: scalp_entry_quote.json carries `quote_received_at` (exchange receipt; 0.07 s behind the write at check).
- OWNER ORDER 20:26Z: experimental BUY delivery PAUSED by removing `PRED_BUY` from `scalp/telegram.json` kinds
  (backup telegram.json.bak-20261205T202645Z; read each sender pass, installs never touch it). The target scalper
  keeps running in shadow and records every BUY/target/exit (status KIND_DISABLED_NOT_SENT). PRED_SELL is sent only
  for a BUY whose notice was SENT -> no orphan SELLs (audit: 0 ever; 0 duplicate SENT BUY/SELL texts). FINAL5,
  account (REAL_*/MANUAL_*), feed and risk kinds unchanged. Resume BUYs only with a validated after-fee candidate.
- FINAL 5 MIN: 24 h 87.2% / 48 h 88.8% / 7 d 84.0% correct, but 100% agreement with the Kalshi favourite (mean
  implied 0.85-0.89): no independent edge yet. Its "Confidence: N%" is the measured hit rate at that price level
  (n >= FINAL5_HISTORY_MIN), not the price.
- Archive (owner authorised copy, NOT deletion) started 20:41Z: `archive/signals_monitor_20261205/` on the desktop
  via hardened `archive_signals_monitor_offbox.sh` (dry run verified); 8770 unaffected at start (state 0.4 s, 20 ms).

## Three-agent checkpoint 2026-12-05 20:30Z

Ownership (avoid conflicting edits): **Claude** = production integration/deploy: `scripts/smart_scalp_service.py`,
`scalp_notify.py`, `telegram_policy.py`, `scalp_targets.py`, `scalp_master.py`, `deploy/oracle/*`. **Codex** =
predictive research/training: new `scripts/research_*.py`, `research_artifacts/**` (new files only; frozen artifacts
read-only). **Copilot** = verification/CPU/memory: tests, review notes, proposals as separate commits on its branch.
Claude reviews and integrates; nobody else installs.

- 8770 `117bfb7` INSTALLED 08:10:20Z (CI-gated wrapper, first report gate passed, 90 s soak), 12 h 0 restarts.
  Live: `above_70c_hard_max` withheld 5,530; 23 BUYs delivered since, all 47-70c, **0 above 70c**; MASTER v0
  settle/hit5 recorded per side in `master_shadow.jsonl`; scalp_entry_quote.json rewritten each loop.
- `9f46b2a` (pushed 20:14Z, CI-gated install pending): sender also requires the EXCHANGE quote <= 10 s old
  (`quote_received_at`), withholds if the ask rose > 1c above the advertised entry or the advertised SELL target no
  longer clears both fees by 1c; Copilot 1ad9483 policy-before-DEFER. Copilot 8e8c1f1 confirmed already integrated.
- Live target-scalper (frozen target-table-v1, NOT validated) by entry band, executable-bid exits after fees:
  POST-CAP 22 scored: 41-50 n5 40% -15.4c; 51-65 n8 37.5% -22.3c; 66-70 n9 44.4% -16.4c => **-18.3c/trade**.
  All history 268: 41-50 n35 -9.0c, 51-65 n42 -1.8c, 66-70 n28 -8.3c, 71+ n163 -2.6c (avg loss 41-51c vs win 19-24c).
  => the table's sub-70c targets have no after-fee edge; owner decision requested on keeping these BUYs delivered.
- Dev bundle handoff to Codex: `handoff/dev_bundle_20261205.zip` (local only, never committed), manifest sha256
  2ca21eab6b5c2ce04dfa2648157287536de34579f3c389abd5e2baf3826d978d, all 3 files verified against the manifest.
- Oracle 20:16Z: 8768 public server 46% CPU / 1.4 GB RSS / 393 MB swapped (largest consumer); 8770 8% CPU 165 MB;
  swap 1.17 GB used but si/so = 0 (cold pages, not thrashing); disk 15 GB free.

## Takeover 2026-12-05 06:50-07:40Z — Claude owns Codex's assignment (Codex out of credits)

- Branch `fix/opening-selection-learning`. Codex `codex/sledgehammer-scalp-economics` b42b5d5 fully merged.
  Copilot `copilot/sledgehammer-integration-20261205` 9cc6176 reviewed: install first-report gate, chunk-safe
  high-water cursor, exporter batch reads integrated in 517e042; report memoization and duplicated visibility test
  NOT taken (reasons in commit).
- 0284578 OWNER ENTRY RESTRICTION: scalp BUY hard max 70c on the fresh executable ask (UP/DOWN) in scalp_targets,
  pred_buy, telegram_policy, and a sender re-check at delivery against `scalp/scalp_entry_quote.json` (fails
  closed -> ENTRY_PRICE_NOT_SENT). 66-70c needs >= 3c after-fee net at the target; < 20c withheld
  (VALIDATED_BELOW_20C False). Also fixes the flaky loopback test (drain body before early 403).
- 13fd626 MASTER v0: `scripts/research_master_v0.py`, artifact `research_artifacts/master/master_v0.json`
  (sha256 LF 886337290ca08d11896fe4a27a1792db0f98e362b672ac989b1f1315e3f56862), shadow inference in scalp_master.
  Registered cohorts: dev Dec 2 19-24Z + Dec 5 00-04Z (34 markets), calib Dec 5 04-05:30Z, valid 05:30-07:10Z
  (6 markets each); Dec 3-4 excluded. PROSPECTIVE (untouched): 2026-12-05 07:15Z - 2026-12-07 00:00Z.
  Valid: settle head 0.314 log loss vs market ask 0.204; hit5 0.587 vs base 0.668 (market-only 0.594); acting on it
  -9.5c/trade. Not validated, not promoted.
- Band study (dev bundle, unconditional entries, 0/3/5/10/15 s delays, +1..+12c objectives): EVERY band negative
  (-2 to -6c/trade); 66-70c +12c ~0. Live target-scalper ledger (241 scored, Dec 2 23:21Z - Dec 5 06:50Z):
  71+ = 161 trades -2.65c; 41-50 -7.97c; 51-65 +2.32c (33, noise); 66-70 -6.89c; no 1-40 trades (no table targets).
- WHY no candidate beats the baseline (dev bundle, 5 s delay): break-even needs the profitable rate 9-15 points
  above unconditional entry in 21-65c (window-end losers average -25..-36c vs winners +4..+14c), 0-4 points in
  66-70c. Stops of 10c/20c reshape the distribution but net stays ~ -4..-5c (= spread + fees): contract prices are
  close to a martingale at 2-5 min, so exits/targets cannot create edge; only predictive information can.
  Lead-lag entry (10 s Coinbase move, 5 s delay, 20-70c): dev -4.4c, check -2.6c (13) - lead gone by 5 s.
  Kalshi ask-queue depletion (same ask, size -30..-90% in 10 s; `scripts/research_queue_depletion.py`): dev -4.7..
  -6.3c, check -4.0c (369, 33 markets); the ask had already stepped up before the 5 s entry in 44%.
  Conclusion: limitation = absence of exploitable signal in the tested feature families at realistic delay, not
  calibration or labels; next: features available BEFORE the move (queue depletion on Kalshi itself, Engine C
  sequences on Dec 5+ data), and entries that do not pay the full spread (a MANUAL resting-bid entry would; owner decision, never automatic).
- 7e52003 deploy-workflow full suite failed (logs need auth); likeliest cause the loopback RST flake fixed in 0284578.
- NEXT: CI green on 517e042 -> set S= in /tmp/inst.sh, upload ops/inst_8770.sh, nohup launch; verify_8770.log;
  check ENTRY_PRICE_NOT_SENT / withheld above_70c in /scalp/api/status target_scalper. Engine C/I training after
  Dec 5 19:00Z. Storage archive awaits owner approval.

## Continuation 2026-12-05 03:20-04:45Z

- 8770: c429be8 rolled back cleanly (startup starvation); cfdde91 INSTALL_OK 04:04Z, but its first full-history
  fill still stalled the quote loop (state age up to 107 s, 04:08-04:14Z). Steady state after fill: state age 0-5 s,
  status API 0.03-0.5 s (was 3.7-13.9 s). b6db5e2 (CI green): 5000-row chunks with pauses, only scored fields
  cached (8770 had 261 MB swapped), SCALP2-P panel recomputed at most every 10 min; live-ledger snapshot: first fill
  27.5 s, steady 0.7 s (was 13-32 s), identical to full recompute. Install armed 04:48-04:52Z via
  ops/inst_8770.sh (enters only between the old build's stalls; no retry after a rollback) + ops/verify_8770.sh.
- Integrated Copilot 11425df (d42eb3d; kept the target-scalper path, no TESTING relay, no 60 s cooldown) and Codex
  b42b5d5 (df47b08; research/offline only).
- Real-data blocker: pinned exporter 3cddb7c refused by its own scan cap on the 55 GB journal. Built the bundle from
  the private research_scalp extracts instead: handoff/dev_bundle_20261205 (107 markets, manifest sha256
  2ca21eab6b5c2ce04dfa2648157287536de34579f3c389abd5e2baf3826d978d), Codex verifier passes. Six candidates + adaptive
  targets run at 3/5/10/15 s: no validated candidate (research_artifacts/hznp/six_candidates_dev_20261205.json).
- FIRST 6: model v0 weights ~0 (always WAIT) = genuine abstention. Opening 60 s flow sign: dev 59.6% -> later 40%
  (unstable, rejected). Dec 3-4 forward extracts stay protected (prospective only, per Codex).
- Storage: / 133 GB, 17 GB free. 8768 journal 59 GB (+~1.5 GB/day, live). OLD 8765 journal
  kalshi-ai-trading-bot/data/signals_monitor.db = 44 GB, last written 2026-11-19, no process holds it,
  kalshi-signals.service inactive. Proposal (OWNER APPROVAL for deleting the original): compressed verified archive
  (zstd, idle I/O, free-space guard), hash-verified round trip, then remove original -> ~+35-40 GB.

## MAX ACCURACY sprint — 2026-12-05 02:15-03:05Z

Root causes found (measured, not guessed; details in commit messages):
1. 8768 alert "database is locked": sent.sqlite3 is rollback-journal; the opening-window capture cron held a read
   cursor while doing a full scan of all coinbase trades (venue PK plan), runs overlapped every 15 min (3 at once).
   Fixed 4f99b25/84c0bf7/dd3b12c (+venue index use, release DB first, prefix id parse, flock in crontab). Lock errors
   since: 0. My own catch-up run at 02:21Z caused the 7:21 PM MST burst (killed 02:22Z).
2. Official outcomes stalled since 2026-12-02 21:16Z: 8768 /api/market-history ~56 s > 10 s client timeout.
   089f5a7: Kalshi public settled list (one request/10 min), server page as fallback. Installed 8768 alerts dd3b12c at
   02:57Z: INSTALL_OK restarts=0; 221 outcomes backfilled, 0 conflicts.
3. 8770 FEED DOWN every 3-5 min (82/24 h): slow_worker performance()/tp_metrics re-parsed the full ledger each minute
   (13-32 s; main loop blocked on GIL 20-60 s, measured via thread wchan vs state age). c429be8 caches parsed rows
   (identical output, regression test). Recent FINAL 5 WAITs were all `unavailable_at_cutoff` (infrastructure).
4. Baseline load: A1.Flex 1 OCPU, hypervisor steal ~31%, 8768 prediction loop ~39% (by design, cycle 2.8 s).
   8768 journal 55 GB growing ~1.5 GB/day, ~17 GB free: disk risk within ~10 days (owner decision needed).

Audit (official Kalshi results, as of 02:31Z): combined opening 53.2% (47 calls/95, 24h), 51.7% (238/663, 7d);
MINUTE-6 FINAL 97.2% (35/36, 48h), 88.8% (111/125, 7d); FINAL 5 91.0% (61/67, 24h), 83.4% (337/404, 7d);
FIRST 6 0 directional calls. Target scalper 24h: 94 trades, 59.6% target hit, 70.2% profitable, -2.24c/trade,
avg win +13.4c, avg loss -39.2c, max DD $2.78; 7d: 222 trades, -3.81c/trade.
Codex exec audit (dev block, 14 markets): stops cut avg loss to ~-10c but no exit policy is positive.

Next: install 8770 c429be8 after CI (guarded installer, no open position, a few min into a market); forward
extraction days/2026-12-03-full + 12-04-full running on server (scalp3/fwd_extract.log) -> rerun exit audit on
forward data; Engine C/I training after ~3 days of levels (Dec 5 evening).

## RULE (re-stated 2026-12-02 20:25Z)
Model selection / validation only on markets opening before 2026-12-02T03:30Z. Earlier Engine D v2 numbers in this
file used all of Dec 2 (overlap with XEX-TOX) and are superseded by the re-run with `--val-end`.

## 2026-12-02 20:16Z — 8770 `9449de7` installed (owner's simplified outputs)
- Telegram: FINAL 5 MIN three lines (measured confidence n>=30 else 'not calibrated'); TESTING BUY/SELL three
  lines from the shadow scanners (opt-in kinds TESTING_BUY/TESTING_SELL enabled in telegram.json 20:17Z; backup kept).
  Verified: TESTING BUY 1.1 s, FINAL 5 MIN 0.9 s delivery. Orphan-SELL defect fixed in `7a78499` (install after CI).
- Dashboard: collapsed SLEDGEHAMMER 1 RESEARCH section (MASTER + A-K, research scoreboard). API 0.18 s.
- Shadow scanners feeding TESTING BUY are NOT profitable so far (pressure 120 scored, 44% profitable, -$7.17).

## RESUME HERE (checkpoint 2026-12-03 20:35Z)
Production (Oracle, systemd, independent of any desktop): 8770 `f15ea16` (policy gate, PRED_* kinds, target scalper,
FINAL 5 MIN owner format); 8768 alert service files from `f15ea16` (legacy opening/minute-6 texts suppressed, FIRST 6
MIN three-line notice); collector level capture `d1a07de`; kalshi-xvenue; derivatives. telegram.json kinds: account/
safety + PRED_FINAL5/PRED_BUY/PRED_SELL (FINAL5, RESEARCH_FORECAST, TESTING_* removed => rollback-proof).
Pinned research-stream disclosure in Telegram (message 3684).
Hourly server checkpoint: cron :09 -> ~/dual-ai-alerts/ops/checkpoints.jsonl (append-only).
Overnight (21 h unattended): all services up, 0 restarts; Telegram every hour (BUY/SELL/FINAL5 + FIRST 6 MIN).
LIVE independent scalps (target scalper): 101 trades, 54% target hit, 61% profitable, -$7.14 (-7.1c/trade) -> NOT
profitable; consistent with held-out independent-trade test (-12.6c, n=15). Multi-engine gates gave no improvement.
Server load: 1 core saturated (load ~7, swap ~700 MB) since ~06Z; 8768 engine missed openings 08:00-09:45Z (cause
inside 8768, not investigated yet; no broad journal scans). Do NOT run test suites on Oracle (use CI).
DONE 2026-12-03 21:22Z: 8770 `5dd31fa` (one open scalp per market; soak tolerant of the saturated core) and 8768
alert files `3b169d2` (FIRST 6 MIN claim status). Verified live: BUY/SELL same side, TARGET REACHED x2, FINAL 5 MIN,
FIRST 6 MIN SENT; 0 restarts. Two earlier attempts were safely rolled back by the soak (no code change applied).
NEXT RESEARCH: scalp decision layer still unproven — try (1) exit-rule research (earlier time exits / stop on bid
deterioration) on independent trades, (2) entries conditioned on master recorder agreement once >= 2 days of rows,
(3) Engine C training on level history (>= 2026-12-05), (4) Engine F with >= 5 days of derivatives.

## 2026-12-02 21:11Z — 8770 `b291267` installed (fix + owner formats), 90 s installer soak + 90 s watch passed
- 0 restarts, 0 errors, research panel 12 rows, scanners SCANNING (passed through DATA STALE at start-up), API
  0.02-0.22 s, 3.8% CPU / 123 MB. Telegram: FINAL 5 MIN three lines; TESTING BUY/SELL (SELL only after a
  delivered BUY). FIRST 6 MIN Telegram format = 8768 production minute-6 message: unchanged, awaiting owner decision.

## 2026-12-02 20:46Z — INCIDENT: 8770 crash after installing `2162fa4`; rolled back to `cfbf1e5` at 20:47:44
- Cause: research panel concatenated scanner 'open' fields; a DATA STALE view holds a count (int) -> TypeError out
  of the main loop; systemd restarted 8770 once (~16 s down). Same code in `9449de7` (no crash in its 30 min).
- No open position; account/alert services unaffected. Rollback verified (build cfbf1e5, 0 restarts, no errors).
- Fix `09d1cb1` (type-tolerant + safe_build guard + regression tests); installer now soaks 90 s (no restart, health
  passing) before INSTALL_OK, else automatic rollback (`8455d4a`, Linux-tested). Reinstall after CI.
- Rule: after every 8770 install, watch NRestarts + API for >= 90 s, not one probe.

## PRIORITIZED TASK QUEUE (resume here after a restart)
1. DONE: collector level capture (19:08Z, `d1a07de`); 8770 master recorder (19:37Z, `cfbf1e5`). Engine I trade collector
   (19:45Z, `c36f24c`, `kalshi-xvenue`). Server load unchanged (~3.2). Frozen tests: decision needs strict AND clarified readings (provenance
   disclosed in both freeze files).
2. Engine D v2 (local, background): Chronos-Bolt tiny/small, Chronos-2, TimesFM 2.5, TiRex — BTC and Kalshi-mid
   forecasts, standalone + incremental over BASE and BASE+TOX+CHART2 (`research_engine_d2.py`, cache
   `handoff/xex/d2cache`). Record results; if any adds value, freeze for prospective test.
3. Memory: 8770 RSS sampler `~/dual-ai-alerts/ops/mem-8770.log` (5 min, 24 h from 16:57Z). Plateau ~158 MB after
   restart so far; investigate only if it grows steadily.
4. Engine G: calibration of both live scanners from their ledger rows (reliability by p bin) once >= 100 scored.
5. Master ablation: run `research_master.py` on `scalp/master_shadow.jsonl` daily after install.
6. Engine C: after ~3 days of level history, compact causal models offline.
7. Engine F: derivatives features (funding, OI, basis) once >= 5 days collected.
8. Daily: FLIP1 evaluator. XEX-TOX (complete ~04:30Z Dec 3) and XEX-CHART2 (~17:30Z Dec 3): export fresh Kalshi
   capture + book/cross seconds from Oracle, then ONE run of `research_xex_frozen.py --test ...` (no refit).
   Pre-start pipeline check (in-sample, not a result): CHART2 -1.5c/call, TOX -0.6c/call.
9. Feature-family ablation (`research_ablation.py`) locally after Engine D finishes (memory).
10. Full local test suite before installs if the Actions outage continues (Linux-only files excluded).

## 2026-12-02 15:18Z — 8770 `6bfbef1` installed
- Continuous opportunity scanner (SHADOW): both contracts every engine step for the whole market with the frozen
  XEX-TOX model (sha256-pinned on LF bytes); multiple independent opportunities per market (60 s cooldown per side,
  <= 3 open), horizon exits at the executable bid after fees, scanning resumes after exits. First 45 min: 16 shadow
  signals, 14 scored, net -$0.39 (tiny sample; no claim).
- Quote freshness fix: minute-scale reporting moved off the quote loop (was blocking Kalshi polling 11-14 s every
  minute: 609 gaps > 10 s in 12 h). After install: 0 gaps > 10 s in 15.5 min, max 2.7 s. Scalp ledger and horizon
  journal now WAL.
- 30 s start-up grace for stale-quote alerts after a restart (a restart with an open position had sent one false
  DATA STALE). Installs now wait until no real position is open.
- CI caught a Linux-only model-digest mismatch (CRLF vs LF) before deployment; reproduced on Linux and fixed.

## Notes
- FLIP1 daily evaluator failed on 2026-12-02 00:20 with "database is locked" (collector outage); re-run 05:20Z
  succeeded after the WAL fix (no spec change).
- Research reads of the live order-book DB are safe under WAL (73 s full-table read verified, collector unaffected).
