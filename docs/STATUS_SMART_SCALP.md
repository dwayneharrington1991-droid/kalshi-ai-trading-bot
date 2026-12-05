# Smart Scalp — status checkpoint

Branch `fix/opening-selection-learning` (pushed). Updated 2026-11-30 (UTC). Paper / shadow only; manual trading only.

## What is running (Oracle)

| component | state | version |
|---|---|---|
| Production 8768 (predictions, scoreboard, Telegram) | unchanged, HEALTHY | build `363a4af`, model `b50b9dc30f6d664c`, threshold 0.55 |
| Telegram opening + minute-6 alerts | unchanged, delivering (SENT) | alert service untouched |
| `kalshi-smart-scalp` (paper, port 8770, localhost) | active | see "Installed scalp commit" below |
| Tailscale serve (tailnet only, no Funnel) | `/` -> 8768, `/scalp` -> 8770 | added `/scalp` 2026-11-30 00:05Z |
| FRONTIER1-P (late-market accuracy, prospective) | daily 00:40Z, resumable extractor | spec sha 25ac3608… unchanged |
| FLIP1 | daily 00:20Z | unchanged |

Dashboards (tailnet only; the iPad/phone must have the Tailscale app connected to this tailnet):
- original: https://<your-tailnet-host>/
- Smart Scalp: https://<your-tailnet-host>/scalp

## Research results (exact, not estimates)

- SCALP1 (registered 2026-11-29 23:17Z, amendments A/B before any result): 1321 markets; dev 792 / TEST 529.
  Development selection frozen (`research_artifacts/scalp1/selection_dev.json`, sha256 19cd3361…).
  One-time TEST: **no strategy supported** — every scalp selection net negative after costs (S0 -3.5c, S1 -5.2c,
  S2 -1.2c, S3 -4.8c, S4 -2.8c per trade). TEST markets are spent and never reused.
- SCALP1 describe (model-free): 30-90c contracts reach +5c net within 120 s ~51-57% of the time, but +5c before
  -10c only 33-43% (breakeven ~67%); <10c contracts rarely move +5c; after a -5c dip, mid-priced contracts get
  back to breakeven within the window 70-83% of the time.
- SCALP2 (development markets only, 528 train / 264 validation): fees (~2.7-3.3c per round trip) are the largest
  cost; spreads ~0.6c; fills are adversely selected (2 s latency fills you mostly when price moves against you;
  opportunities fill 35-42% vs 61-67% otherwise; filled opportunities net +6.5-7.1c). Target-hit model AUC
  0.65-0.73, top-decile hit rate ~2x base, but top-decile net -3.5 to -4.5c: **no tradeable candidate**.
- SCALP2-D adaptive HOLD/EXIT (train-fitted continuation model, validation 264 markets, same entries): fixed
  +5/-10/240 s policy -3.81c/trade vs adaptive -3.77c (difference +0.04c, CI -0.09..+0.17c): exits are not the
  problem; on dips below -3c the model chose HOLD 62% of the time (4076/6526).
- SCALP2-E entry execution (validation, 30 scenarios: latency 2/5/10 s x limit ask / +1c / +2c / any / resting
  bid; all decisions and train-fitted top-decile signals): **no candidate** (every CI < 0). Filling at any price
  (98-99% fills, no selection) still nets -3.9c; latency 2 -> 10 s barely changes net (-3.81 -> -3.75c) but halves
  opportunity fills (41% -> 23%); resting at the bid is worst (-6.2..-7.0c; -4.5c even at an assumed zero entry
  fee); top-decile signals -3.7..-4.2c. Conclusion: the binding constraint is the bracket economics after ~3c of
  fees + spread, not fill mechanics.
- SCALP2-F human-speed delays (3/5/10/15 s on entry and exit; validation): no candidate. With an ask limit, genuine
  opportunities fill 37% / 31% / 23% / 19% (others ~66%), fills average 2.0 / 2.4 / 3.3 / 4.1c BELOW the signalled
  ask (adverse selection), net -3.6..-3.9c per trade; any-price fills ~-3.9c. Implication: a paper BUY at "ask or
  better" is stale after ~5 s.
- SCALP2-G Kalshi benchmark (validation, Codex-corrected executed labels): a model using only Kalshi-derived
  inputs (ask, spread, contract momentum, time left) predicts target hits as well as the full model with BTC
  distance/volatility/momentum/order flow (best AUC 0.72/0.67/0.64/0.65 at 30/60/120/240 s; full - Kalshi-only
  AUC CIs span 0 at every horizon). Corrected executed-label base rates: 9.3/15.7/19.7/21.5%. BTC and order-flow
  information is already in Kalshi's quotes at these horizons.
- Installed paper service: `db28980` (CI green) at 2026-11-30 02:04Z; verifier: all services active, 8768 HEALTHY
  363a4af, Telegram SENT, private URLs 200 (tailnet only), restart restored 0 open positions (none open), 230 legacy
  signals marked UNSCORED (old build recorded no spike outcomes).
- Final-5 (minute 10, FRONTIER1 holdout 504 markets): Kalshi mid 84.4% accuracy at 94% coverage, Brier 0.129;
  a dev-fitted blend of Kalshi + fair value + engine did not beat Kalshi (Brier 0.1312 vs 0.1290). The outlook uses
  the Kalshi mid and always says NO TRADE (no edge).

## Rejected strategies (do not reuse SCALP1 TEST for tuning)

S0_ALL, S1_DV_EDGE, S2_MOMENTUM_LAG, S3_CHEAP_REVERSAL, S4_ENGINE_EDGE — scalp and hold-to-settle selections.
They continue unchanged in the paper service as the registered prospective run.

## Codex integration (2026-11-30 ~01:25Z)

Merged with merge commits (histories preserved; nothing cherry-picked or overwritten):
- `11c040f` smart-scalp independent validation (based on Claude `048bf01`): fresh, size-qualified fills; crossed /
  conflicting-duplicate book levels rejected; out-of-order, future and after-close receipts rejected; order-arrival
  latency on the quote clock; append-only exit requests restored after restart; manual positions without an
  executable bid show WAIT (no inferred recommendation); target-hit counted on executed net (`target_net`); final-5
  only from a quote received at minute 10..10:04 and only from the Kalshi mid; `execution_version: causal-quotes-v2`
  on every event; SCALP2 runner fixes (executed-bid labels, past-only threshold folds, absolute timestamp boundary,
  duplicate-market rejection) and adaptive-exit fresh-bid requirement. The archived SCALP2 reports stay unchanged
  and are exploratory (Codex: labels used the exit trigger; adaptive study used a stale-quote fallback).
- `f96cfed` last-two-minute flip research runner (offline; probabilities null until authorised BRTI data and a
  frozen prospective evaluation; no endpoint, no Telegram).
- `45290df` five-line accuracy audit (evidence-cutoff aware, official-settlement import) + shadow-lock loads the
  pinned CAND2 artifact once per watch (installed shadow_code unchanged until a separate install).
- Open item from Codex (NOT changed; needs owner approval because it alters future Telegram calls): the notifier
  returns WAIT at exactly P(UP)=0.45 (binary floating point of 1-0.55) while the shadow scorer counts DOWN.

## New since the first install

- SCALP2-P (registered 01:25Z): live scoring of the frozen TRAIN-only logistic target-hit predictor
  (`research_artifacts/scalp2/logistic_target_hit.json`, sha256 89b70a76…) at 30/60/120/240 s; measurement only.
- Manual BUY accepts the actual fill time; red DATA NOT CURRENT banner when feed or quote > 10 s old.

- 2026-11-30 (925ba81): separate PAPER Telegram notice stream (`scripts/scalp_notify.py`, unit `kalshi-scalp-telegram`,
  outbox `~/dual-ai-alerts/scalp/notify.sqlite3`, switch `~/dual-ai-alerts/scalp/telegram.json`); see docs/smart-scalp.md
  "Telegram". Opening alerts untouched. Page: server-clock freshness, signal countdown, Telegram/opening-alert health.
  Codex 76458a4 merged (polling recovery, idempotent manual confirmations, separate scoreboards, release verifier).
- Dashboard access: the tailnet had only Oracle + an iPhone; an iPad must join the same tailnet (Tailscale app, same
  account) before either URL resolves. The 8768 page needs iPadOS >= 16 until the AbortController fallback (in source)
  is deployed to 8768 through the guarded deploy.
- SCALP3-PT preregistered (`research_artifacts/scalp3/prereg_s1_profit_take.json`); arm not yet installed.
- 2026-11-30: 925ba81 installed 20:20Z; PAPER Telegram stream ENABLED 20:22Z after a labelled TEST (SENT, 1.24 s).
- READ-ONLY real-position sync (`scripts/scalp_account.py`, unit `kalshi-scalp-account`; docs/smart-scalp-account-sync.md):
  auto-detects your own BTC 15-min fills/sales/settlements (GET-only allowlist; trading-capable keys refused), weighted
  average entry, exact fees, realized net, reconciliation vs position_fp; engine adds HOLD / EXIT WATCH / RISK / TIME /
  DATA STALE from the live bid; short Telegram formats. Oracle has NO Kalshi key: live sync waits for the owner's
  read-only key (setup steps in the doc). Codex 40a500d (fill-sync audit hardening) fast-forward merged.

- 2026-12-01 00:38Z installed `5db8d3b` (CI green): Codex 9f82db8 merged (executable-size / quote-linked expiry /
  pre-dispatch recheck / advice invalidation / postflight / net-per-signal research), owner's 2-line Telegram formats,
  routine HOLD + paper CLOSED dashboard-only, stale-settlement notices suppressed, `kalshi-scalp-account` active and
  NOT_CONFIGURED (no key on Oracle; 0 sockets). Verifier passed; 8768 363a4af HEALTHY; openings/minute-6 SENT.
- Live (prospective) accuracy at 00:00Z: FINAL 5 MIN 63/75 correct (84%), 12 WAIT, Brier 0.133 (87 markets); target-hit
  predictor AUC 0.69/0.67/0.66/0.65 (30/60/120/240 s); every scalp book negative net per signal after fees
  (S1_DV_EDGE -2.8c/signal, -5.2c/trade; non-AI control -1.9c/signal). No profitable strategy.

## Install / rollback

- Install paper service from a CI-green commit: `bash ~/dual-ai-alerts/ops/install_smart_scalp.sh <40-char sha>`
  (refuses unless disk >= 10 GB, memory >= 1 GB, 8768 HEALTHY; backs up the previous code dir to
  `scalp_code.prev-<ts>`; ledger kept).
- Rollback: `sudo systemctl stop kalshi-smart-scalp; mv ~/dual-ai-alerts/scalp_code ~/dual-ai-alerts/scalp_code.bad-<ts>;
  mv ~/dual-ai-alerts/scalp_code.prev-<ts> ~/dual-ai-alerts/scalp_code; sudo systemctl start kalshi-smart-scalp`.
- Scalp Telegram off: set `{"enabled": false}` in `~/dual-ai-alerts/scalp/telegram.json` (effective < 1 s) or
  `sudo systemctl disable --now kalshi-scalp-telegram`.
- Disable entirely: `sudo systemctl disable --now kalshi-scalp-telegram kalshi-smart-scalp` and `tailscale serve --set-path /scalp off`.
- 8768 deploys: guarded `deploy/windows/Deploy-Preview8768.ps1`; `13a043b` (storage fix + panels) was rolled back by
  the postflight CPU gate on a sample-timing artifact (same-build variance shown); not retried; gate unchanged.

## Next priorities

1. Prospective paper results of the frozen books (needs hundreds of markets before any conclusion).
2. Fill model / entry timing: the measured loss mechanism is adverse selection at 2 s latency plus fees; candidate
   directions are resting (maker) limit entries in research only, larger targets, fewer trades.
3. 8768: decide how to handle the CPU-gate sampling artifact (owner decision; gate not modified).

## 2026-12-01 02:52Z — cdb47ee installed
- Codex a6a7373 integrated (fast-forward; CI green). The live-experimental delivery mode is present but NOT enabled; Telegram stays in legacy mode.
- SCALP3-PT arms `S1_PT3` / `S0_PT3` are recording silently (0 notices). The 300-market confirmatory count starts with the 03:00Z market on 2026-12-01.
- Verifier: all units active; 8768 HEALTHY on 363a4af; openings and minute-6 SENT; 0 duplicates; 0 late BUYs; account sync NOT_CONFIGURED.
- Research results: docs/scalp3-tpx-final5m-findings.md. No take-profit setting is profitable, and no FINAL 5 MIN method beats the Kalshi price.

## 2026-12-02 05:04Z — 8a40887 installed (Sledgehammer 2 reliability)
- Account sync: heartbeat decoupled from Kalshi requests; heartbeat, account-data, quote and liquidity freshness
  are separate; one outage + one recovery notice; partial fills of one order share one notice (1.5 s settle by
  execution time); fill direction verified against Kalshi settlement records.
- Real-position alerts: NEAR RISK LIMIT / RISK LIMIT / MARKET CLOSING SOON (90 s, 30 s; independent of other
  states) / DATA STALE (quote) / NO FULL-SIZE BID / live CHECK POSITION; safety alerts bypass quiet windows;
  closed-market mismatches dashboard-only.
- FINAL 5-MINUTE CALL: Kalshi-implied probability shown separately from measured historical accuracy (n >= 30);
  10 s decision window; honest WAIT when no fresh quote.
- Order-book collector (6f7887f): WAL journal + non-wedging writer; verified a 73 s full-table read on the live
  file with collector rows <= 1.3 s old. Gaps (not backfilled): 2026-12-01 23:19:45Z-2026-12-02 02:36:32Z and
  02:49:36Z-02:52:11Z.
- Research: XEX-TOX toxicity candidate frozen (research_artifacts/hznp/xex_frozen_toxicity.json); prospective
  test of 100 markets from 2026-12-02T03:30Z pending. No actionable BUY/SELL signals.
