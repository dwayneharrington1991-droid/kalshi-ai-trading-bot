# SLEDGEHAMMER ROAD TO 90 — development checkpoint 2026-12-12

Status: DEVELOPMENT ONLY. Nothing here is independent prospective validation. No production model, threshold,
or frozen study was changed. BUY alerts remain paused.

## Integration
- PR #21 (Codex, draft) pinned at `0823c1a5cf925a34a3f8c041686ddd47a96872f8`: 33 focused tests passed locally
  (BIDSHADOW-1 scorer, lower-price scalps, MASTER coordination, ops) with the research venv (NumPy 2.5.5, scikit-learn 1.9.1).
- Integration branch `integrate/pr21-sledgehammer-matched` adds `scripts/research_road90_dev_bid.py` only.

## Data used
- r3 FIT export, 2026-12-08 00:00Z to 2026-12-09 04:00Z: 112 markets, `kalshi.jsonl.gz` sha256
  `fbd8dc25e0390845238ee09646c4ae2262db0409d8950c1832267584133f3f18` (manifest-verified 9/9 earlier).
- Not read: calibration export, prospective window (from 2026-12-10 10:00Z), BIDSHADOW-2 (from 2026-12-12 00:00Z).
- Reuse caveat: this window was already used to fit the frozen r3 bid models. Results below are development only.

## Experiment: executable bid forecasting, 180/210/240/270/300 s
- Entry: UP and DOWN executable ask after a 5 s manual delay; exit at executable bid h seconds later.
- Fee: ceil(0.07 * p * (1-p)) per contract on entry and exit. Decision grid every 15 s; quote staleness limit 10 s.
- Split: first 78 markets train, last 34 test (chronological).
- Models: persistence (current bid), momentum extrapolation, ridge, gradient-boosted regressor (HGB).
- Policy: enter when HGB predicted after-fee net exceeds a threshold chosen on train (grid -2 to +3 cents).

| Horizon | Test samples | MAE persistence | MAE ridge | MAE HGB | HGB vs persistence (95% CI, $) | Target-hit Brier HGB / base rate |
|---|---|---|---|---|---|---|
| 180 s | 2,988 | 0.1490 | 0.1495 | 0.1517 | +0.0027 [-0.0010, +0.0068] | 0.164 / 0.204 |
| 210 s | 2,852 | 0.1642 | 0.1645 | 0.1685 | +0.0043 [-0.0012, +0.0099] | 0.157 / 0.192 |
| 240 s | 2,716 | 0.1806 | 0.1792 | 0.1813 | +0.0007 [-0.0049, +0.0066] | 0.150 / 0.180 |
| 270 s | 2,580 | 0.1951 | 0.1919 | 0.1943 | -0.0008 [-0.0072, +0.0058] | 0.141 / 0.167 |
| 300 s | 2,444 | 0.2096 | 0.2047 | 0.2075 | -0.0021 [-0.0084, +0.0042] | 0.136 / 0.156 |

Ridge is nominally below persistence at 240–300 s, but no interval was computed for it. HGB never beats persistence
with a CI clear of zero.

Policy (test, after fees, per contract; CI = market bootstrap):

| Horizon | Unconditional mean (trades) | Model-threshold mean (trades, coverage) | Profitable | CI |
|---|---|---|---|---|
| 180 s | −3.6¢ (2,988) | +1.2¢ (183, 6.1%) | 44.8% | [−5.0, +7.2]¢ |
| 210 s | −3.5¢ (2,852) | +1.3¢ (242, 8.5%) | 45.5% | [−4.0, +6.5]¢ |
| 240 s | −3.4¢ (2,716) | +2.4¢ (226, 8.3%) | 50.0% | [−2.2, +7.0]¢ |
| 270 s | −3.2¢ (2,580) | +2.5¢ (293, 11.4%) | 51.5% | [−2.3, +7.2]¢ |
| 300 s | −3.0¢ (2,444) | +4.5¢ (287, 11.7%) | 53.0% | [+0.3, +9.5]¢ |

Caveats:
- The chosen threshold (+3¢) sits at the top of the tested grid for every horizon, so the true optimum may be higher.
- Five horizons were tested on one 34-market window with no correction for multiple comparisons. Only the 300 s
  lower bound is above zero, and it is the least reliable of the five.
- A price-only baseline (bid/ask/spread without microstructure) was not run. Target-hit Brier scores therefore
  partly reflect price level, which is not evidence of predictive skill.
- Target-hit base rates are 72–81%, so most opportunities "hit" the 3¢ target; the target is not demanding.

## Remaining blockers and next work
- Independent validation requires a registered cohort outside the fit window and the protected windows.
- BIDSHADOW-1 snapshot and receipt not located (searched desktop repo, research_r3, and Oracle data directories).
- MASTER v0 frozen snapshot not located.
- Still to do: price-only baseline; time-to-target and adverse-excursion models; MASTER coordination challengers;
  engine ablation; regime weighting.
