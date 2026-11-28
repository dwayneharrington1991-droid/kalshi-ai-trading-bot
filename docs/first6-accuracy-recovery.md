# FIRST 6 MIN accuracy audit

Run `python -m scripts.audit_first6_model` from the checkout. To compare the arithmetic
with recorded behavior, Claude can supply a consistent read-only alert-ledger export and run
`python -m scripts.audit_first6_model --ledger PATH`. The audit selects only
`first6-logit-v0-20261122` and reads no outcomes. It reports the coefficient hash,
the observed range and call counts, invalid values, and mismatches against the frozen rule.

## Why the model produced WAIT

The implementation uses five standardized features and clips each to ±5. The intercept is
−0.18804469, giving an intercept-only P(UP) of 45.3127%. Even allowing all five inputs
to move independently to their clip limits, their combined logit contribution can change
the intercept by at most ±0.04496997. The resulting outer P(UP) range is 44.2008%–46.4292%.
At the unchanged 55% confidence rule, UP is unreachable. DOWN requires P(UP) at or below
45%. The operator-reported 45.03%–45.56% band is entirely in WAIT territory.
The 387-record count and that band remain operator-reported until a ledger export is supplied.

The small coefficients and the class prior explain the narrow range. They do not establish
why training shrank those weights. Reproduce the fitted coefficients on the original,
receipt-proven training rows and check the selected penalty, target balance, feature missingness,
and calibration before attributing it to regularization, drift, or feature wiring. Rank AUC
now reports discrimination separately from whether the model clears the decision threshold.

## Evidence and next comparison

The prior 128-market classifier test was 69/128 with Brier 0.2485, near its base rate.
That test accuracy is not the realized directional accuracy of a zero-call policy.
The AI #1 probability-only challenger made 63 calls, was correct on 34, and had AUC
0.512. Earlier single-feature screens showed inconsistent Kalshi quote and depth-imbalance
effects. No matched outcome-labeled data containing genuine pre-opening walls and continuous
executed-trade coverage is available here. The price-only, price-plus-walls, price-plus-walls-
and-trades, and equal-weight ensemble comparisons therefore have no new market result.

For Claude, request two exports:

1. A read-only FIRST 6 MIN ledger copy for this model's exact decision counts, plus the
   current per-target seven-day aggregate with its period, model IDs, and denominators.
2. For a separately registered comparison, the decision and market IDs, authoritative
   outcome and availability time, stored baseline probability/call, original exchange and
   collector timestamps, and numeric feature families. Include a channel-specific
   continuous trade-coverage interval through each decision. Exclude reserved V3/V4/V5
   and OF1 markets by ID and provide the exclusion counts. Keep the official settlement
   and BTC reference labels separate.

Keep the archived OF1 specs and scheduling unchanged. Its existing collector status
and prior record counts establish availability only. The compact collector table does not
prove genuine exchange and receipt times. Do not use the existing delayed FIRST 6 MIN lock
as a substitute for the opening feature cutoff.

The audit and candidate comparisons run offline. The only runtime refactor names the existing
±5 clip constant. The exact model coefficients, threshold, alerts, and dashboard are unchanged.
