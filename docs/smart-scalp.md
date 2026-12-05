# SMART SCALP (paper / shadow)

BTC KXBTC15M only. Manual trading only. This system never places, cancels or modifies an order, holds no exchange
credentials and sends no Telegram message. The production 8768 dashboard, its five-line scoreboard and the two
existing Telegram alerts are unchanged.

## What runs

`kalshi-smart-scalp` (Oracle, separate process, Nice 19, CPUQuota 10%, MemoryMax 150M):

- every 2 s: public Kalshi order book (depth 5) for the live market + public Coinbase BTC-USD ticker;
- builds rows in the SCALP1 research format and calls the same functions (`scripts/research_scalp.py`), so live
  paper decisions and the retrospective replay use identical fill, fee and feature rules;
- paper books = the SCALP1 selections frozen on 792 development markets (`research_artifacts/scalp1/selection_dev.json`),
  run prospectively without change. Exposure per book per market: <= 3 open positions (pending count), open entry
  cost <= $2.00, realised P&L minus the loss if every open position exits at its stop >= -$0.60 (no stop -> whole
  entry cost); 30 s between signals:

| book | entry rule | exit policy |
|---|---|---|
| S1_DV_EDGE | strike-distance/volatility fair value >= ask + 12c | thesis: exit when fair < ask; -20c stop; 240 s |
| S1_DV_EDGE_SETTLE | same | hold to settlement |
| S2_MOMENTUM_LAG | BTC 30 s move >= 2 sigma toward the side, side mid moved <= 2c | +15c / -20c / 240 s |
| S2_MOMENTUM_LAG_SETTLE | same with 1.5 sigma | hold to settlement |
| S3_CHEAP_REVERSAL | ask 10-30c, moved >= 1 sigma against over 120 s, turning >= 1.5 sigma (15 s) | +3c / -20c / 120 s |
| S3_CHEAP_REVERSAL_SETTLE | same with 1.0 sigma | hold to settlement |
| S0_CONTROL | non-AI: one entry per minute, sides alternating | trailing: after +5c exit at half the best; 240 s |

- retrospective result (SCALP1 TEST, 529 held-out markets): **no strategy supported**; every scalp book was net
  negative after costs (S1 -5.2c, S2 -1.2c, S3 -4.8c per trade; buy-at-market -3.5c). The live run is the
  independent prospective check, not a claim of edge.
- paper fills: ask of the first quote at/after signal + 2 s, only if <= the signalled ask and the displayed size
  covers the order (otherwise MISSED); exits at the executable bid after 2 s; Kalshi taker fee on both legs;
- HOLD / EXIT (paper books): exactly the registered policy above; hard limits (risk, time, end of market at close-30 s)
  always apply. For YOUR confirmed positions: hard limits, then your target, then a thesis-break warning (fair value
  more than 5c below the bid while losing). A temporary loss above the risk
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

Two independent streams share the existing bot and chat:

* **Opening alerts** (COMBINED CALL, AI #1, AI #2, FIRST 6 MIN, MINUTE-6 FINAL) — unchanged, sent by
  `kalshi-dual-ai-alerts`. Nothing in the scalp code reads, delays or modifies them.
* **Smart Scalp PAPER notices** — the paper service queues notices into `~/dual-ai-alerts/scalp/notify.sqlite3`
  (INSERT OR IGNORE on a unique dedup key); the separate unit `kalshi-scalp-telegram`
  (`scripts/scalp_notify.py --run`) delivers them. Every message starts with `🧪 SMART SCALP` (or `🧾` for your
  confirmed positions, `🔭` for the final-5 outlook) and says **PAPER / UNVALIDATED — not a trading instruction**.

Kinds: PAPER_BUY (UP/DOWN, coalesced to one per market and side per minute, ask/bid with size, signal time,
**expiry 5 s after the signal**, each strategy's target/stop/hold, expected net "NOT ESTABLISHED", validation
status), PAPER_HOLD (state change only: in profit / below entry / no bid; first after 30 s, then ≥180 s apart),
PAPER_EXIT, PAPER_CLOSED (net after both fees), RISK_WARNING (within 2¢ of the stop), TIME_WARNING (30 s before
the maximum hold, or 90 s before close), DATA_STALE / DATA_RECOVERED (once per outage), FEED_FAILURE (sender
watchdog: the paper service stopped updating), FINAL5 (distinct from MINUTE-6 FINAL), MANUAL_* for positions you
confirmed (informational; never presented as a verified instruction). HOLD/EXIT/CLOSED come only from confirmed
paper fills or your confirmed fills. The non-AI control book never notifies.

Delivery policy (`~/dual-ai-alerts/scalp/telegram.json`, read every pass):

| key | default | meaning |
|---|---|---|
| `enabled` | `false` | master switch for the scalp stream only |
| `kinds` | all | kinds that may be delivered |
| `per_minute` | 6 | rolling 60 s cap (+3 reserve for exits/warnings; HOLD dropped first) |
| `per_market_low` | 12 | BUY+HOLD per market |
| `quiet_windows` | `[[0,30],[360,390]]` | seconds after each open when nothing is sent (openings go out at ~6–12 s, minute-6 at ~366–371 s) |

A notice is claimed (`SENDING`) before the HTTP call, so it is delivered at most once even if the sender crashes;
failures are recorded, never retried. A BUY whose remaining life is under 1 s is recorded `EXPIRED_NOT_SENT` and
never delivered; non-expiring notices older than 60 s (closed: 15 min) are `STALE_NOT_SENT`. Delivery latency is
stored per notice and shown on the page (TELEGRAM card). Credentials come from the same private 0600 file as the
opening alerts and are never logged. Disable: set `"enabled": false` (takes effect within 0.5 s) or
`sudo systemctl disable --now kalshi-scalp-telegram`.

Real-money recommendation mode does not exist. Enabling it would need: a prospective SUPPORTED validation (positive
net after fees with a CI above zero on markets never used for development), an owner decision, and a separate
message format; until then every scalp message is PAPER / UNVALIDATED.

## Before any real-money alert (needs explicit owner approval)

1. SCALP1 retrospective TEST result for the frozen selection (net > 0 after costs, beats S0 control, Holm-adjusted).
2. Prospective paper results from the live service (>= 400 markets, frozen rules).
3. Owner approval of the alert cadence and of replacing/adding Telegram messages.

Ledger: `~/dual-ai-alerts/scalp/scalp.sqlite3` (append-only events, final5). Undo: `sudo systemctl disable --now
kalshi-smart-scalp`.
