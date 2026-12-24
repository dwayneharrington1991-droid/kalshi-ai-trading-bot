# ROAD 94 — COMMAND 90287 evidence record (OPERATION FLIP)

Research only. No automatic trading, no orders, no Telegram sent, no production change, no fee values invented.
Dates are UTC. Evidence is descriptive unless marked otherwise.

## 1. Registered windows (before any fit)
File: research_artifacts/cohorts/flip-specialists-90287-windows.json (sha256 in the .sha256 file). Registered 2026-12-20T05:37:20Z.

| Window | Start (UTC) | End (UTC) | Status |
|---|---|---|---|
| fit | 2026-12-17T18:00Z | 2026-12-19T06:00Z | registered, no fit run |
| calibration | 2026-12-19T06:00Z | 2026-12-19T18:00Z | registered, no calibration run |
| freeze gap | 2026-12-19T18:00Z | 2026-12-20T06:30Z | no use |
| prospective | 2026-12-20T06:30Z | 2026-12-21T06:30Z | not yet elapsed; sealed |

- Eligible market counts (distinct KXBTC15M tickers with any record received in window; regex count over recordings, scratchpad count2_90287.py; both windows had a recorded orderbook for every market counted): fit 59 markets, calibration 49 markets. These counts exclude the recording gaps. Two-sided low-price eligibility was NOT counted, so these are upper bounds for fit eligibility.
- No window overlaps the protected windows (asserted in code; protected boundary Dec 17 18:00Z).
- Known recording gaps (no file): Dec 18 01:00–17:00Z; Dec 19 01:00–03:00Z; Dec 19 23:00Z–Dec 20 01:00Z. Any state
  bridging a gap must be excluded.
- Open item: `primary_horizon_s` is not yet set. It must be fixed in the registry before the fit.
- Limit: the file is not a sledgehammer-cohort.v1 registry (no dependency fingerprints), so the PR #46 packet runner cannot read it.

## 2. Reconciliation of 470 vs 719 (from the ledger file, not the heartbeat)
- Outcome ledger v1 has 32,491 lines: 29,076 `scored`, 2,205 `no_observation_before_close`, 1,210 `beyond_expiry`.
- The recorder restarted at 01:43:58Z on Dec 19 (old pid 32132 → new pid 32072). The file is append-only.
- Rows written by pid 32132 before the restart: 249 scored. Rows written by pid 32072 (the first heartbeat, 01:44:06Z): 28,827 scored (matches its counter).
- At the earlier check: 470 (counter of the current process) + 249 (earlier process) = 719 (file). No duplicates across the two processes (unique key check).
- Note: the counter counts matured horizons, not decisions. 4,594 unique decisions have a 5-second outcome.

## 3. Constant feature
- Feature index 3 was `target − ask` where target = current ask. Verified over all 5,179 v1 feature rows: value 0.0 in every row.
- Fix (feature recorder v2, PR #49 branch commit f66bbd5): the element is dropped (15 features kept), named in `feature_names`. New ledger `flip_specialist_features_v2.jsonl`. v1 kept unchanged.
- Label is no longer a feature. It is defined in the outcome ledger (section 4).
- Test: test_constant_target_feature_is_removed_from_recorded_vector (pass).

## 4. Round-trip costs
- v1 subtracted only one slippage (0.005) from a round trip. Corrected in v2: entry fill = ask + 0.005, exit fill = bid − 0.005, round trip = 0.010.
- Fees: no fee value is used. The official Kalshi fee schedule could not be retrieved this session (HTTP 429). The repo documents a quadratic fee with multiplier 1.0 (docs/paper-auto-trade.md), but that is not the official source, so it is not used. Fields `fee_entry`, `fee_exit`, `appreciation_after_fees` are null with `fee_status=unverified_official_schedule_not_retrieved`.
- Net-after-fee results therefore cannot be reported. Net-before-fee results are reported with the 0.010 round-trip slippage.
- Test: outcome test asserts 2×0.005 and null fee fields (pass, 14 tests in the two recorder files).

## 5. Live recording status (feature recorder v2, pid 31940 at 05:38Z)
- Restarted by me at 05:35Z (old launcher 13688 and child 32072 stopped by PID); the supervisor relaunched it.
- Pending decisions held in memory at the restart (~252) were dropped without outcome rows. They are reported as unscored.

## 6. Descriptive price-band results (v1 outcomes, round trip 0.010, fees unverified)
Descriptive only. Decisions overlap in time within a market, so rows are not independent. No predictive claim.
- Net round-trip positive rates and mean gross moves by band are in the table generated from `flip_specialist_outcomes.jsonl`
  (scratchpad script stats_90287.py). Largest sample: 0–5c UP h5 n=1,448, netRT>0 3.7%.
- Band 20–100c in the table includes asks exactly at 0.20, because the band function uses an open upper edge. Minor label issue; not used for any decision.
- No genuine reversal precursor has been identified. That needs a registered test on the fit window.

## 7. Blockers (not done)
- Fit of the four specialists: not run. Reasons: (a) the PR #49 pipeline needs a sledgehammer registry packet from the PR #46 runner, which is not complete; (b) features exist only from Dec 19 22:16Z (live), so fit and calibration need an offline point-in-time replay tool that does not exist yet; (c) fee not verified; (d) primary horizon not registered.
- Validation (precision, recall, false warnings, lead time, after-fee): not possible until the prospective window ends 2026-12-21T06:30Z.
- Telegram: nothing sent. FLIP WARNING needs owner policy decision. WATCH drafted only (docs/ROAD94_90287_TELEGRAM_DRAFTS.md).
- Official fee schedule: needs a retry of kalshi.com/docs/kalshi-fee-schedule.pdf later (HTTP 429 now).
