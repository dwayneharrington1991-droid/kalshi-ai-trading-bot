# ROAD TO 90 completion scoreboard (command 90196)

Rule: a deliverable is COMPLETE only when implementation, integration, tests (pytest exit 0 recorded) and operational
verification all exist. "Software complete" and "validated" are separate columns. Nothing here claims accuracy.

| # | Deliverable | Software | Integration | Operational evidence | Status |
|---|---|---|---|---|---|
| 1 | Second-by-second live shadow scanning (UP and DOWN) | Fast path, incremental live tail of the growing recording (GzipTail), live runner scripts/research_road90_live_worker.py; 9 tests pass | CONNECTED to the live recorder file (1,134,075 ticks in 90 s, 0 rotations). No resident AI models in the worker yet | Run 90 s on the live feed: fast path p50 1.5 us, p99 5.4 us per tick; data lag last 1.96 s (p50 133 s is the initial backlog catch-up). Scheduled Road90ShadowScan remains a 30-min batch (~10 min per pass) | PARTIAL: feed connected; models not yet resident |
| 2 | Predictive BUY and SELL | SELL: band monitor only (sell_watch). BUY: none | Monitor only | none | NOT COMPLETE. No validated holdout exists; both must abstain |
| 3 | Anticipatory FLIP forecasting | flip_advance returns awaiting_data | none | Run 190: flip_advance awaiting_data x3 | NOT COMPLETE. Needs eligible held-out data |
| 4 | Three-line Telegram presentation | format_three_line (scripts/research_road90_delivery.py), 13 delivery tests pass | Not wired to any live record; predictive gate closed | Phone delivery of earlier synthetic messages confirmed by owner; no live send by design | SOFTWARE COMPLETE. Live use blocked by the validation gate |
| 5 | Automatic training, accuracy and profitability | Pipeline: eligibility, labels, holdout, registration; 39+ tests; synthetic lifecycle only | Scheduled Road90TrainingJob (10 min) and Road90TrainingRun (30 min) | Both exit 0, awaiting_data (no eligible labelled rows). After-fee profit NOT measured | SOFTWARE COMPLETE on synthetic fixtures. VALIDATION BLOCKED on eligible data |

## Data-dependent validation (blocked, not software)
- Eligible recordings and labelled rows for every target: none yet.
- Protected-window lookbacks: none registered, so training rows fail closed.
- Calibration, holdout accuracy and after-fee profitability: cannot be measured without the above.

## Remaining software to finish deliverables 1–3
1. Connect the worker to the live recorder feed and keep it running (1).
2. Build BUY and SELL forecasters that abstain without a validated holdout (2).
3. Build a FLIP detector that is scored on held-out data before any alert (3).
