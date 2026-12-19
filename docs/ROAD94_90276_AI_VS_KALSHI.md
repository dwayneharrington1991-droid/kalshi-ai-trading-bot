# ROAD 94 — command 90276 Appendix A: MINUTE-6 AI versus Kalshi (descriptive, read-only, 2026-12-19)

Source: Oracle `sent.sqlite3` (read-only), tables `minute6` (decision-time Kalshi UP/DOWN bid and ask, component outputs) joined to `minute6_outcomes` on ticker. Protected-window restrictions: no training, tuning or selection on any of these outcomes.

## Results (465 called rows: 225 UP, 240 DOWN; every row has both Kalshi asks and an outcome)
- AI accuracy: 415 of 465 = 89.2%.
- Kalshi favored-side accuracy (favored = side with ask >= 0.50): 415 of 465 = 89.2%.
- AI agrees with the Kalshi favored side: 465 of 465. AI disagrees with Kalshi: 0 rows.
- Accuracy by entry price (ask of the called side): 50–70c: 1 row, 0 correct; 70–90c: 190 rows, 158 correct (83.2%); 90c+: 274 rows, 257 correct (93.8%). No calls below 50c.
- Brier score on the UP probability: Kalshi UP ask 0.0905; AI component a_p_up 0.0922 (n = 465). The AI is slightly worse than the market on calibration.
- Bitcoin price baseline: not computed in this pass (the `price` column is the BTC price at decision time; it is the reference for the baseline and was not yet joined to the outcome definition).

## Deployed logic (repo/scripts/minute6_runner.py, repo/src/signals_display/minute6.py)
- Component A (price distance): BTC price versus the market strike. No Kalshi quote is an input.
- Component B (momentum structure): BTC one-minute candles. No Kalshi quote is an input.
- Component C (learned engine): the latest engine P(UP) published before the cutoff. Its own input set was not verified.
- The Kalshi asks are stored with each row but are not inputs to the consensus.
- The call locks at about opens + 6:05 (DECISION_AT_S + 5), roughly 6 minutes into a 15-minute market.

## Interpretation (not a claim of predictive skill)
- On these 465 rows the call always matched the Kalshi favored side. The components are BTC-only, so this is not copying by construction. It means the call and the market use largely the same information: where BTC sits relative to the strike.
- At about minute 6 that information already decides most outcomes. Market-favored accuracy is therefore near the AI's. This shows the call is not anticipatory and adds nothing over the market in these rows.
- Calls cluster on expensive contracts (above 70c). The 94% headline is a high-price settlement pattern, which the owner has ruled out as the objective.
- Brier: the AI component (0.0922) is slightly worse than the market's UP ask (0.0905).
- No disagreement rows exist, so incremental accuracy over Kalshi cannot be measured from this table.

## Still open
- Verify the learned engine (component C) inputs. Confirm whether it uses any market price.
- Other categories (FIRST 6, COMBINED, AI #1/#2, BUY, SELL, FLIP, MASTER) need their own comparison; FIRST 6 table direction is WAIT and needs the delivered text.
