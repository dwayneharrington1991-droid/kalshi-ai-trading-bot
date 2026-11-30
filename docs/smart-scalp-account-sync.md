# Smart Scalp — automatic real-position sync (READ ONLY)

The Smart Scalp page and the scalp Telegram stream pick up **your own manual Kalshi BTC 15-minute trades**
automatically, using no typing. The bot **can only read** your account. It never buys, sells, cancels or changes an
order, and you place every trade yourself.

## How it works

| piece | what it does | can it trade? |
|---|---|---|
| `kalshi-scalp-account` (`scripts/scalp_account.py`) | Holds the read-only key and polls your **fills** (~1 s), **positions** (5 s) and **settlements** (30 s). It rebuilds each position from the authenticated fill records and writes `scalp/account.sqlite3` plus `scalp/account_state.json`. It queues the fact alerts: REAL FILL CONFIRMED, REAL SALE CONFIRMED, POSITION SETTLED and ACCOUNT SYNC STALE/RECOVERED. | No: GET only, four endpoints |
| `kalshi-smart-scalp` (paper service) | Reads `account_state.json`. It never sees the key. It adds the live executable bid, the estimated net if sold now and the state: HOLD / EXIT WATCH / RISK LIMIT APPROACHING / TIME RUNNING OUT / DATA STALE / CHECK POSITION. It queues the position alerts. | No |
| `kalshi-scalp-telegram` | Delivers the queued alerts: deduplicated, rate-limited, never twice, and never during the opening/minute-6 alert windows. | No |

**No-write enforcement:**
- The only network call in `scalp_account.py` uses the constant method `GET`.
- `guard()` rejects every other method, and every path outside `portfolio/fills`, `portfolio/positions`, `portfolio/settlements` and `api_keys`, before a connection is opened.
- Tests (`tests/test_scalp_account.py`) also prove the following:
  - Order create, cancel, amend, decrease and batch requests are impossible, and so are transfers.
  - The source contains no write verb and no order endpoint.
  - A key with **any** `write` scope is refused **before any portfolio read**.

**Source of truth:**
- Exchange fill records, deduplicated by `fill_id`.
- A later contradictory copy of a fill is quarantined, and the first copy is kept.
- Direction comes from the canonical `outcome_side`/`book_side` (YES = UP, NO = DOWN).
- A fill that reduces the held side is a sale at that side's price, because Kalshi nets positions: selling YES at p is the same as buying NO at 1−p.
- Averages are weighted. Realized net = qty × (sale − avg entry) − sale fees − the sold contracts' share of entry fees. Fees are the exact `fee_cost` dollars from each fill.
- Settlement closes any remainder at $1 or $0 from `market_result`.
- The replayed position is checked against `position_fp`. A disagreement shows **CHECK POSITION** and no assessment.
- Nothing is inferred from an order, a paper signal or a message.

**Restarts and outages:**
- State is rebuilt from the stored fills on every start, and fills from the last 24 h are re-read.
- Duplicates and out-of-order pages give the same result.
- A fill first seen more than 5 minutes after it happened is recorded but not alerted, so old trades are never announced as new.
- A 429 response backs off exponentially, up to 30 s.

**Latency:** each fill records exchange time and receipt time. The page shows the median and maximum detection delay. Telegram delivery time is in `notify.sqlite3`. With REST polling, expect about 1–3 s from fill to detection, plus up to 30 s if the fill lands in an opening-alert quiet window (opening alerts always go first). The authenticated `fill` WebSocket is **not used yet**: its handshake and endpoint must be validated against a live read-only key first, and REST alone already reconciles every fill.

**Assessment rules (your position):** hard limits are checked first, in this order:
1. Risk limit reached (net ≤ −risk × qty).
2. Under 30 s to close.
3. Target reached.
4. Under 90 s left.
5. Within 2¢/contract of the risk limit.

Only then come the experimental model checks: fair value more than 5¢ below the bid while at a loss means EXIT WATCH; otherwise HOLD. The defaults are a target of 5¢ and a risk limit of 10¢ per contract, net of fees; to change them, write `{"target": 0.05, "risk_limit": 0.10}` to `~/dual-ai-alerts/scalp/account.json`. Missing quotes, no bid, or a stale sync show **UNKNOWN / DATA STALE**, and no value is ever invented.

## Telegram formats (short; exact examples from the code)

```
🟢 PAPER BUY DOWN — 22¢
BTC 15M 17:30 ET · Expires in 5s (22:21:05 UTC)

🔴 EXIT WATCH DOWN — 36¢
Est. net +$0.61 · you hold 5 @ 22¢ · BTC 15M 17:30 ET · Estimated net profit available · Manual decision

🎯 FINAL 5 MIN — UP
Forecast: closes UP · BTC 15M 17:30 ET · Research only

BOUGHT DOWN — 22¢ × 5
BTC 15M 17:30 ET · real fill · fee +$0.09

SOLD DOWN — 36¢ × 5 · NET +$0.56
BTC 15M 17:30 ET · real fill · position closed
```

What goes to Telegram:
- **Sent by default:** paper BUY entries and paper EXIT; FINAL 5 MIN at minute 10 (UP / DOWN / WAIT); real BOUGHT/SOLD/SETTLED confirmations, sent only from authenticated fills; real-position EXIT WATCH, ⚠️ RISK LIMIT / NEAR RISK LIMIT / CLOSING SOON, ⏱ TIME and DATA STALE warnings; and feed or account-sync failures.
- **Dashboard only** (`QUIET_KINDS`): routine HOLD updates (paper, typed and real), paper CLOSED summaries, paper-only risk/time warnings, and "recovered" notices. To re-enable one, add it to `kinds` in `scalp/telegram.json`.
- **Delivery rules:**
  - Each message is sent at most once.
  - At most 6 per minute in total.
  - Nothing goes out 0–30 s or 6:00–6:30 after a market opens, which protects the opening and minute-6 alerts.
  - Expiry is checked twice: when the message is queued and again just before it is sent.
  - A BUY notice is only sent while the displayed ask has at least 1 contract.
  - Advice is cancelled if the position closes first.
  - A paper settlement found more than 30 minutes after its market closed is recorded silently.

## One-time owner setup (required before live sync)

The service is installed and idles in **NOT CONFIGURED** until a read-only key exists. Oracle currently holds **no Kalshi API key at all**.

1. On kalshi.com, open Account → API keys and create a **new** key with **read-only** permission (scope `read` only). Do **not** reuse any key that can trade. Kalshi's API defaults new keys to full access (`read`, `write`) when no scope is chosen. If the website offers no read-only choice, stop and tell Claude; the service will refuse a trading-capable key anyway.
2. Download the private key file. **Never paste it into chat.** Save it on this PC, for example as `C:\Users\dj_he\Downloads\kalshi-readonly.key`, and give Claude the path plus the Key ID. Claude copies the file to Oracle without displaying it:
   - key file: `~/.config/kalshi-scalp-readonly.pem` (chmod 600)
   - settings file: `~/.config/kalshi-scalp-readonly.env` (chmod 600), containing
     `KALSHI_READONLY_KEY_ID=<id>` and `KALSHI_READONLY_KEY_FILE=/home/opc/.config/kalshi-scalp-readonly.pem`
3. Verify on Oracle: `~/kalshi-ai-trading-bot/.venv/bin/python ~/dual-ai-alerts/scalp_code/scripts/scalp_account.py --check`. It must print `READ_ONLY_VERIFIED`. The running service picks up the key within a second, with no restart.
4. Buy one contract manually. A **REAL FILL CONFIRMED** message and the position on the page are the end-to-end proof; the page then shows the measured fill-detection latency.

Turn it off with `sudo systemctl disable --now kalshi-scalp-account`, or delete the settings file to return to NOT CONFIGURED. Records are kept.
