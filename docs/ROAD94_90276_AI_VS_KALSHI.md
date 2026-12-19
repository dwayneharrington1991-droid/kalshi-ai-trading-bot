# ROAD 94 — command 90276 Appendix A: MINUTE-6 AI versus Kalshi (descriptive, read-only, 2026-12-19)

Source: Oracle `sent.sqlite3` (read-only), tables `minute6` (decision-time Kalshi UP/DOWN bid and ask, component outputs) joined to `minute6_outcomes` on ticker. Protected-window restrictions: no training, tuning or selection on any of these outcomes.

## Results (465 called rows: 225 UP, 240 DOWN; every row has both Kalshi asks and an outcome)
- AI accuracy: 415 of 465 = 89.2%.
- Kalshi favored-side accuracy (favored = side with ask >= 0.50): 415 of 465 = 89.2%.
- AI agrees with the Kalshi favored side: 465 of 465. AI disagrees with Kalshi: 0 rows.
- Accuracy by entry price (ask of the called side): 50–70c: 1 row, 0 correct; 70–90c: 190 rows, 158 correct (83.2%); 90c+: 274 rows, 257 correct (93.8%). No calls below 50c.
- Brier score on the UP probability: Kalshi UP ask 0.0905; AI component a_p_up 0.0922 (n = 465). The AI is slightly worse than the market on calibration.
- Bitcoin price baseline: not computed in this pass (the `price` column is the BTC price at decision time; it is the reference for the baseline and was not yet joined to the outcome definition).

## Interpretation (not a claim of predictive skill)
- In these 465 calls the AI never disagreed with Kalshi's favored side. Its accuracy equals the market-favored accuracy on the same markets, and its Brier score is slightly worse. On this evidence the AI repeats the market's implied side; it provides no incremental accuracy over Kalshi.
- Nearly all calls are on expensive contracts (above 70c). The 94% headline is therefore a high-price settlement pattern, which the owner has ruled out as the objective.
- Disagreement cases are absent, so incremental accuracy over Kalshi cannot be measured from this table.

## Still open
- Confirm from the deployed MINUTE-6 code whether component inputs include the Kalshi price. The source search was started and has not returned.
- Other categories (FIRST 6, COMBINED, AI #1/#2, BUY, SELL, FLIP, MASTER) need their own comparison; FIRST 6 table direction is WAIT and needs the delivered text.
