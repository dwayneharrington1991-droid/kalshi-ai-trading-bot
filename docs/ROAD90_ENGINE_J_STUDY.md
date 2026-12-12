# Engine J anticipation study — FROZEN DEFINITION (R90-118)

Frozen before any evaluation under directive 90154 section 1 (research-design decisions within existing requirements).
Changing any line below after evaluation starts is a protocol violation and must be recorded as a new study.

## Hypothesis
Momentum exhaustion, combined with a Kalshi quote that has not yet caught up with the external venue, anticipates a
reversal onset in the contract price within the advance-warning horizon.

## Features (causal; decision-time data only)
- exhaustion_60: the 60 s external log-return magnitude is falling. Defined as |r60(t)| - |r60(t-15 s)|, where r60 is the
  log return of the external reference over the trailing 60 s. Negative means momentum is decaying.
- kalshi_lag_5: external 5 s log return minus the Kalshi YES-mid change over 5 s expressed as a fraction of the mid
  (the Engine I lead gap). Positive means the external venue moved and Kalshi has not yet followed.
- ext_ret_5 and kal_chg_5 are also recorded for diagnostics only.

## Label
Reversal onset for a side: its executable ask rises at least 0.02 within 15 s after decision time. Not evaluated yet.
PROVENANCE, stated plainly: directive 90155 approved the reversal label only "as specified in 90151", and command 90151
was never supplied in any message. The 0.02 move and the 15 s window are therefore THIS STUDY'S CHOICE, not a quoted
approved definition. They must be confirmed against 90151 when it is pasted; if 90151 differs, this study is superseded
and re-frozen before any evaluation.

## Horizons
Advance-warning horizons 10 s and 15 s (priority, 90152), plus the other approved horizons only as research.

## Partition
Train, validation and untouched prospective evaluation are chronological and separate. The held-out set is not used for
tuning. No data from protected windows is used.

## Status
Definition frozen. Fitting and evaluation: AWAITING DATA (no eligible recordings). Software implementation: see
scripts/research_road90_engine_j_pipeline.py.
