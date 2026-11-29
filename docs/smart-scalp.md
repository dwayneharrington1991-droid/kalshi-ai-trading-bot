# SMART SCALP (paper / shadow)

BTC KXBTC15M only. Manual trading only. This system never places, cancels or modifies an order, holds no exchange
credentials and sends no Telegram message. The production 8768 dashboard, its five-line scoreboard and the two
existing Telegram alerts are unchanged.

## What runs

`kalshi-smart-scalp` (Oracle, separate process, Nice 19, CPUQuota 10%, MemoryMax 150M):

- every 2 s: public Kalshi order book (depth 5) for the live market + public Coinbase BTC-USD ticker;
- builds rows in the SCALP1 research format and calls the same functions (`scripts/research_scalp.py`), so live
  paper decisions and the retrospective replay use identical fill, fee and feature rules;
- paper books, each allowed up to 3 concurrent positions per market, 30 s between signals, $0.60 per-market loss cap:

| book | entry rule (provisional parameters until the SCALP1 development selection is frozen) |
|---|---|
| S1_DV_EDGE (primary) | strike-distance/volatility fair value of the side minus its ask >= 5¢ |
| S2_MOMENTUM_LAG | 30 s BTC move >= 1.5 sigma toward the side while the side's Kalshi mid moved <= 2¢ |
| S3_CHEAP_REVERSAL | ask 10–30¢, BTC moved >= 1 sigma against the side over 120 s and is turning (15 s) |
| S0_CONTROL | non-AI baseline: one entry per minute, sides alternating |

- paper fills: ask of the first quote at/after signal + 2 s, only if <= the signalled ask and the displayed size
  covers the order (otherwise MISSED); exits at the executable bid after 2 s; Kalshi taker fee on both legs;
- HOLD / EXIT: hard limits first (risk limit, time limit, end of market at close-30 s, stale data), then profit
  target, then thesis break (fair value more than 5¢ below the bid while losing). A temporary loss above the risk
  limit is a HOLD, with the reason shown;
- FINAL 5-MINUTE outlook at close-300 s: UP/DOWN when the Kalshi mid is >= 55% / <= 45%, else WAIT; the fair-value
  model is shown for agreement; always "NO TRADE" unless a validated edge exists; scored against official outcomes.

## States

SYSTEM INACTIVE (feeds failing > 15 s) · INSUFFICIENT DATA (no opening anchor or volatility yet, e.g. the first
~100 s of a market or a service start mid-market) · NO TRADE (live, no rule fires) · WAIT (cooldown / cap) ·
BUY UP NOW / BUY DOWN NOW (paper signal).

## Your manual positions

Page: `https://<tailnet host>/scalp` (tailnet only). "I BOUGHT" records side, your fill price, contracts and risk
limit; the engine then shows HOLD or EXIT NOW with your entry and quantity. "I SOLD" records your actual fill;
estimated P&L and actual filled P&L are kept separate. Nothing is sold automatically.

## Telegram

Alert texts (BUY, HOLD/EXIT, FINAL 5-MIN) are rendered into the page and the ledger as
`TELEGRAM_PREVIEW_NOT_SENT`. A BUY text shows a probability only for a SUPPORTED prospective validation; until then
it reads NO TRADE with a `[PAPER: would say BUY ...]` note.

## Before any real-money alert (needs explicit owner approval)

1. SCALP1 retrospective TEST result for the frozen selection (net > 0 after costs, beats S0 control, Holm-adjusted).
2. Prospective paper results from the live service (>= 400 markets, frozen rules).
3. Owner approval of the alert cadence and of replacing/adding Telegram messages.

Ledger: `~/dual-ai-alerts/scalp/scalp.sqlite3` (append-only events, final5). Undo: `sudo systemctl disable --now
kalshi-smart-scalp`.
