# Engine H: minute-10 Kalshi-mid rule, scored against official settlement outcomes

Date: 2026-12-12. Development only. Research only.

## Source
- Located: `final5` table in the Oracle scalp database (`~/dual-ai-alerts/scalp/scalp.sqlite3`). Columns: ticker, ts,
  p_up_kalshi (Kalshi YES mid), p_up_fair, forecast, up_bid, up_ask, distance, outcome (official settlement UP/DOWN), detail (minute).
- Exported once through a single read-only query: 1,151 rows, ordered by ts. Local copy kept outside the repository.
- Minute range of the snapshot: 600.0 to 656.7 seconds after open (minute 10).

## Definition
Engine H = the Kalshi YES mid at minute 10 (`research_road90_engine_h.py`, engine version H-kalshi-mid-minute10/1,
model_digest None because no model is fitted). Abstains when the mid is missing or the snapshot is outside 600-660 s.

## Result (through the engine interface, on the real snapshot)
- Rows 1,151; abstentions 50 (all `no_kalshi_mid`); scored 1,090 (rows with an official UP or DOWN outcome and a mid).
- Brier 0.1362; hit rate (mid >= 0.5 predicts UP) 0.7991; constant 0.5 Brier 0.2500.
- Calibration by mid bin (UP rate): 0.0-0.1: 0.041 (n=222); 0.1-0.2: 0.240 (129); 0.2-0.3: 0.194 (93); 0.3-0.4: 0.403 (67);
  0.4-0.5: 0.492 (65); 0.5-0.6: 0.525 (80); 0.6-0.7: 0.714 (70); 0.7-0.8: 0.712 (73); 0.8-0.9: 0.837 (98); 0.9-1.0: 0.964 (193).

## What this does and does not show
- The minute-10 market mid is itself informative about settlement. This is a property of the market, not of any model.
- It is NOT a predictive model with an edge, and it makes NO after-fee profitability claim.
- Engine H is a reference against which other engines are compared; it does not represent a tradable signal.

## Status correction
The snapshot (Oracle final5) and the dev bundle overlap protected window 8 ("explored_dec1_7_bundle_and_forward", 2026-12-01 to 12-07). The Engine H scores above are therefore EXPLORATORY, not confirmatory evidence.
