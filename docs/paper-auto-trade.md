# AUTO-TRADE TESTING (paper only)

This module simulates entries and exits. It never submits, cancels or modifies a real order, holds no credentials, and has no live mode. `src/paper_trading/live_adapter.py` is an inert stub that raises an error and contains no order code. Building a working adapter needs your explicit authorization, then a separate API and fee verification, an independent review by Claude and Codex, and a separate commit and deployment step. Nothing switches paper mode to live.

The five AI calls, Telegram and the research experiments are untouched. The service only **reads** the alert ledger.

## Risk controls (`Config`)

| Control | Default |
| --- | --- |
| Entry cost per position (contracts × ask + entry fee) | ≤ $2.00 |
| Open positions plus pending entries | 1 |
| Entries per market | 1 (no re-entry, no position increase) |
| Entry window | 0–120 s after the open |
| Entry price range | 0.15–0.85 |
| Net profit target, after entry and exit fees | $0.10 |
| Net loss limit | $0.60 |
| Maximum hold | 600 s |
| Trading cut-off | No orders in the last 60 s before the close. Positions are held to the official settlement ($1/$0, no fee). |
| Daily realised loss cap | $4.00, then entries halt |
| Emergency stop | The file `~/dual-ai-alerts/paper/EMERGENCY_STOP` halts entries and exits at the executable bid. |
| Stale quote | Older than 5 s: no action. An order with no fresh quote within 10 s is recorded as MISSED. |

## Execution accounting

- **Orders:** taker IOC at the best displayed level. The YES ask is 1 − the best NO bid; Kalshi returns bids only.
- **Fills:**
  - A fill is confirmed only by a quote received at least 0.5 s after the order.
  - It fills only if that quote is still at the limit price or better.
  - The filled quantity is the smaller of the order and the displayed size. Any remainder is cancelled and recorded as a partial fill.
  - If the price has moved away, the order is recorded as MISSED.
- **Fees:** `ceil(0.07 × multiplier × qty × p × (1 − p))`, rounded up to the cent, charged on entry and on exit.
  - This is the same formula the bot already uses with Kalshi's recorded `fee_multiplier`, which is 1.0 and quadratic on the KXBTC15M snapshots.
  - Kalshi's fee-schedule PDF returned HTTP 429 when I tried to fetch it, so it must be re-verified before any live work.
- **Ledger:** `paper.sqlite3` `paper_events` is append-only (triggers refuse UPDATE and DELETE). It records START, ORDER, FILL, PARTIAL_FILL, MISSED, SKIP, CLOSED, SETTLED, HALT and RESTART.
- **Restarts:** after a restart, orders that were pending are void and never assumed filled.

## Strategy

There is **no validated strategy**. The service uses the COMBINED CALL at the opening only as a labelled *unvalidated* test signal, to exercise the accounting. Its 7-day record is 57.5% on 32% coverage, and the price paid at entry already reflects much of that. Paper results are not evidence of profitability, and a strategy must pass its own prospective test.

## For Codex: please review independently

1. The entry-size bound, including the fee.
2. That pending orders count toward exposure.
3. That a fill can only be confirmed by a later quote.
4. That partial exits keep the remaining position.
5. That settlement pays out with no fee.
6. Daily-cap and emergency-stop halting.
7. That the summary is computed from the ledger alone.
