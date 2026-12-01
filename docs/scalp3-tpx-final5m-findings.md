# SCALP3 take-profit and FINAL 5 MIN method research — 2026-12-01

Research only. No live alert, model, threshold or strategy was changed by these results. All real trading stays manual.

## 1. SCALP3-PT confirmatory arm (prospective)

`S1_PT3` (frozen S1 entry, exit +3¢ net / −20¢ / 120 s) and its Kalshi-only comparator `S0_PT3` (control entries, same exit) run as **silent research books** in the paper service from release `cdb47ee` onward. They send no Telegram, show no BUY preview and stay out of the overall paper P&L.

The preregistered test (`research_artifacts/scalp3/prereg_s1_profit_take.json`) counts only from the first market opening after that install, and needs 300 markets (about 75 hours). It is scored once, at the end, with no interim tuning. `scripts/research_scalp3_pt.py` (Codex) is the offline scorer for paired evidence.

## 2. SCALP3-TPX exploratory replay (this session)

`scripts/research_scalp3_tpx.py` replays frozen S1_DV_EDGE signals (fair − ask ≥ 12¢) on archived executable quotes:
- **Policies:** 48 exit grids (targets +1/+2/+3/+5¢ net × stops 5/10/20¢ or none × 60/120/240 s), the frozen thesis exit, and hold-to-settlement.
- **Delays:** 2, 3, 5, 10 and 15 s on both entry and exit.
- **Fills:** an entry fills only at or below the signalled ask with at least 1 contract displayed; unfilled signals count as $0. An exit needs a bid with at least 1 contract after the delay.
- **Protected data:** SCALP1 TEST markets are refused in code.

### Development (SCALP1 development markets only)
- **Data:** 572 markets with signals, split by time into 381 training markets (2,302 signals) and 191 validation markets (1,263 signals).
- **Training result:** no policy is positive at any delay. The best on training at every delay is hold-to-settlement, at −0.8 to −1.5¢ per signal.
- **Validation:** none of the +1/+2/+3/+5¢ targets is positive at any delay. All lose about 1.9–2.6¢ per signal, and their 95% market-clustered confidence intervals are entirely below zero. The registered PT3 at 2 s is −2.1¢ per signal (CI −2.6 to −1.5).
- **Exit misses:** 25–44% of target triggers were no longer achievable once the delay had passed, and this rises with delay.
- **Adverse selection is the main cause.** At a 2 s delay, filled signals' price falls 2.4¢ over the next 60 s while missed signals' price rises 3.4¢. At 15 s the gap is −6.5¢ against +7.1¢. You get filled mostly when the price is moving against the signal.

### Fresh exploratory check (markets opening 2026-11-30 04:45Z → 2026-12-01 01:45Z; 57 markets, 334 signals)
The policy set was fixed and committed (`4f7d3d3`, `tpx_dev_report.json`) before any fresh market was read.

| policy | 2 s | 5 s | 15 s |
|---|---|---|---|
| PT3 +3¢/−20¢/120 s (registered) | −2.3¢ [−3.2, −1.3] | −2.1¢ [−3.3, −0.9] | −1.7¢ [−3.0, −0.3] |
| +1¢/−20¢/120 s | −2.4¢ | −1.7¢ | −1.9¢ |
| +2¢/−20¢/120 s | −2.3¢ | −1.9¢ | −1.8¢ |
| +5¢/−20¢/120 s | −2.2¢ | −2.1¢ | −1.6¢ |
| frozen thesis exit | −2.3¢ [−5.0, +1.0] | −1.9¢ | −0.8¢ |
| hold to settlement | +0.2¢ [−6.7, +7.9] | −0.5¢ | +0.7¢ |

All figures are net per signal, with unfilled signals counted as $0; brackets are 95% market-clustered confidence intervals.
- **PT3 at 5 s:** wins 50% of filled trades, but the −20¢ stop against +3¢ wins makes the expectancy negative.
- **Fills and exits:** 58% of entries are missed, and 32% of target exits are gone after 5 s.
- **Drawdown:** about −$6 to −$8 per 57 markets at 1 contract per signal.
- **Regimes:** no regime is positive. Low volatility and minutes 10–15 are the worst.

**Conclusion:** none of the take-profit settings makes S1 profitable after fees and realistic delays. The confirmatory arm keeps collecting as registered; nothing is promoted.

## 3. FINAL 5 MIN methods (FINAL5-M)

`scripts/research_final5_methods.py` compares methods at minute 10, scored on identical markets. Development is the first 60% of FRONTIER1; the holdout is the last 40% (re-used, so retrospective only); fresh is FRONTIER1-P, markets opening on or after 2026-11-30T00:00Z.

| | markets | Kalshi Brier | best challenger, Brier − Kalshi [95% CI] | Kalshi live rule (0.55/0.45) |
|---|---|---|---|---|
| development | 746 | 0.126 | stack (fitted here) −0.001 [−0.003, +0.001] | 581/702 = 82.8%, WAIT 5.9% |
| holdout (re-used) | 504 | 0.129 | mean(Kalshi, fair) +0.001 [−0.002, +0.005] | 399/473 = 84.4%, WAIT 6.2% |
| fresh | 98 | 0.135 | mean(Kalshi, fair) −0.002 [−0.009, +0.005] | 69/84 = 82.1%, WAIT 14.3% |

- **Engine probability:** significantly worse than Kalshi on development and holdout.
- **Fair-value model:** worse on development and holdout.
- **Stack:** its tiny in-sample gain reverses on the holdout and on fresh data.
- **Verdict:** no method beats the contemporaneous Kalshi price; the live minute-10 rule stays as it is.
- **Live scoreboard:** 63/75 directional calls correct (84%), 12 WAIT, 87 markets, Brier 0.133. That matches the retrospective level.
- **Caution:** this is a settlement forecast late in the market, when the price already reflects most of the move. High accuracy here is not a trading edge.
