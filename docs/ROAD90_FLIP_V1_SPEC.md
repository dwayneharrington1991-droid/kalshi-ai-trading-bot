# FLIP V1 predetermined specification (command 90205)

Committed BEFORE any V1 outcome is observed. These definitions may not be changed after V1 outcomes are seen.
Protected V0 outcomes are NOT used for any V1 choice.

## Object
A cheap executable contract (side S = YES or NO) whose executable entry ask is in (0, 10] cents, predicted to APPRECIATE
by a fixed target before significant appreciation begins.

## Causal trigger at decision time t (receipt time; uses only data received up to t)
- S executable ask at t lies in (0, 10] cents.
- S ask rose by at least 0.5 cent over the last 5 s.
- The opposite side's ask rose by less than 0.5 cent over the same 5 s (no confirmed opposite move).
- S ask at t is less than 3 cents above S ask 5 s earlier (not already appreciated significantly).
Nothing else triggers a V1 record. No forced calls.

## Predicted target and horizons
- Predicted target = entry ask (cents at t) + 3 cents, fixed.
- Recorded horizons: 10, 15, 20 seconds (primary). 5, 30, 45, 60, 120 are reserved and not yet recorded.

## Outcome definitions (predetermined)
- TARGET ATTAINED: the executable EXIT BID of side S (best bid of S at time t') reaches the predicted target at some t'
  in (t, t + horizon]. A generic 2-cent move does not count.
- ANTICIPATED: the appreciation onset (first t' in (t, t + horizon] with S ask >= entry + 1 cent) occurs AFTER t.
  Advance-warning time = onset - t. (Onset is judged on data after t only.)
- LATE: the appreciation onset is at or before t. Not counted as anticipated.
- INCORRECT (direction): no target attainment within the horizon.
- PENDING: horizon not yet elapsed in recorded data. UNRESOLVABLE: recorded data does not cover the horizon.
- After-fee return (unverified fee formula, from ledger.fee_cents): (attained exit bid - entry ask) minus fee on entry.
  Reported only when attained; otherwise the gross path is recorded with status incorrect.

## Deduplication and baselines
- Unique candidate = (market, side, decision_t). The three horizons are NOT independent opportunities.
- Episodes: candidates for the same market and side within 10 s are one episode.
- Matched baseline: the same cheap-price universe at random decision times (no trigger), reporting the base rate of
  target attainment at each horizon.
- Rebounds (contract-price) and settlement-direction reversals are reported separately. Settlement results are not
  measured by V1 and are marked not measured.

## Restrictions
Manual research only. No actionable delivery. No order is placed, modified or cancelled.
