# Zero-shot forecaster evaluation on protected recordings — PRE-REGISTRATION (command 90212)

Committed BEFORE the evaluation script is run or any zero-shot outcome is examined.
Authorization: 90212 — reporting only. No training, calibration, threshold tuning, model selection, ensemble weighting
or promotion based on these results. Results and recordings stay local. Nothing is sent to Telegram.

## Models and verified horizon limits (from adapter code)
- TiRex: up to 64 steps. Horizons evaluated: 5, 10, 15, 20, 30, 45, 60.
- Chronos-Bolt: up to 64 steps (native). Horizons evaluated: 5, 10, 15, 20, 30, 45, 60.
- TimesFM 2.5: up to 128 steps. Horizons evaluated: 5, 10, 15, 20, 30, 45, 60, 120.
- Chronos-2: up to 1024 steps. Horizons evaluated: 5, 10, 15, 20, 30, 45, 60, 120.
Requests beyond a model's limit are not made (no unsupported forecasts).

## Input
- Price series: YES mid = (best YES bid + best YES ask) / 2, on a 1-second grid, built causally from recorded books
  across all protected recording files in time order (order-book state carried across files; gaps invalidate).
- Context: the last 256 grid values before the decision time (CONTEXT_CAP).
- Decisions: a market is eligible at time t when it has 256 prior grid values and 120 s of later grid values.
  Candidate times are every 60 s within each eligible market. Sample: a seeded random draw of up to 400 decision
  times per model (seed 212), the same decision set for all models.

## Target quantities (YES side only; the NO side is the mirror)
- actual_h = mid at t+h (grid). move_actual_h = actual_h - mid(t).
- forecast_h = the model's median forecast at step h. move_pred_h = forecast_h - mid(t).

## Metrics (pre-registered)
1. Directional accuracy at each horizon: among decisions where BOTH move_actual_h and move_pred_h are non-zero,
   the fraction where their signs agree. Reported with n and a 95% Wilson interval.
2. Persistence baseline: predict zero move. Reported as the fraction of decisions with an exactly unchanged mid at h
   (the no-move base rate), for comparison only.
3. Momentum baseline: predict the sign of the 5-second mid change before t. Directional accuracy on the same
   decisions, same rule as metric 1.
4. Point error: MAE of forecast_h against actual_h, and MAE of the persistence forecast (mid(t)) against actual_h.
5. Dynamic-target error: predicted maximum of the median path over the horizon minus the realised maximum mid
   over the horizon, in cents. Reported only as an error, not as target-hit accuracy.

## Reporting
- Every model reported side by side at every evaluated horizon. No pooling of models. No ranking used for selection.
- Results written to a local JSON file only. Recordings are not copied.

## Not claimed
No calibrated probabilities. No accuracy generalisation beyond this sample. No protected-window result is used
for later training, tuning or selection.

## Clarification added before any outcome was examined (90212)
The grid is forward-filled: every second from a market's first observed second to its last carries the most recent
observed mid (causal; no future values). Without this the grid is sparse and most decisions lack the required 256
prior seconds. The evaluation script builds the grid this way; no outcome has been computed at the time of this note.
