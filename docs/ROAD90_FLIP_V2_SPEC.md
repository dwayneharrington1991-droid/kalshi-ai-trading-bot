# FLIP V2 specification: dynamic AI price targets (command 90207). Committed before any V2 outcome exists.

## Principles
- No fixed profit target. V1 (entry + 3c) remains a separately evaluated baseline and is not changed.
- A target exists only when an eligible, validated forecasting model supplies it. Otherwise the target is ABSENT and
  the record abstains. No target is manufactured.
- Four quantities are kept separate and never mixed: predicted contract price; probability of reaching that price;
  calibrated model confidence; settlement probability.
- An executable pre-close exit (an actual executable exit bid) is never confused with a 100-cent settlement payout.

## Target contract
- Range: executable venue-supported prices, from the lowest executable price up to 100 cents.
- Output fields per record: entry_ask_c, predicted_target_c (or ABSENT), target_source (model id), horizon_s,
  reversal_onset_estimate_s (or ABSENT), liquidity_at_target (or ABSENT), model_digest, input_freshness_s, latency_s.
- Recorded horizons: 10, 15, 20 s primary; 5, 30, 45, 60, 120 s reserved.

## Outcome definitions (fixed before scoring)
- TARGET HIT: an executable exit bid of the predicted side is >= predicted_target_c at some t' in (decision_t, decision_t + H].
- EXIT-ZONE HIT: executable exit bid within the predicted exit zone (zone defined by the model at record time).
- DIRECTIONAL: the executable bid ends the window above entry_ask_c.
- ANTICIPATED: target-path onset after decision_t (see V1 definitions). LATE otherwise.
- ABSENT target: scored only for the abstention count; never counted as a hit or a miss.
- Error metrics: target error = (best executable bid reached - predicted target) in cents; time-to-target error.
- Small / medium / extreme bands are reported separately, defined by predicted move size (<=5c, 5-20c, >20c).
- Baseline comparison: V1 fixed +3c, and a matched no-model baseline at the same decision times.

## Revisions
Target revisions are new ledger records with their own timestamps. Original records are never edited.

## Restrictions
No protected-window outcomes for training, calibration, model selection or thresholds. Manual research only.
Nothing here is an actionable alert until the validation gate passes.
