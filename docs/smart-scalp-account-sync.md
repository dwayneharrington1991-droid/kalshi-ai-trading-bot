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

## Telegram formats (short)

```
🧾 REAL FILL CONFIRMED
BOUGHT DOWN — 22¢ × 5
KXBTC15M-… · fee $0.09 · 20:31:05 UTC
seen 1.2s after fill · monitoring started

🧾 HOLD DOWN (experimental)
You hold DOWN 5 @ 22¢ (confirmed) · est +$0.12
KXBTC15M-… · 6m10s left

🧾 EXIT WATCH DOWN — bid 36¢ (target reached, experimental)
⚠️ EXIT WATCH DOWN — bid 12¢ (hard risk limit reached)

🧾 REAL SALE CONFIRMED
SOLD DOWN — 36¢ × 5
NET: +$0.56 (this sale, after fees)
Position closed · total +$0.56
```

HOLD is sent only when the state changes (in profit ↔ below entry): the first no earlier than 30 s after the buy, then at most every 3 minutes. Each EXIT WATCH, RISK and TIME alert is sent at most once per position and quantity. Paper scalp signals remain a separate stream (`🧪 PAPER SCALP …`). The five-line opening alerts are a different service and are unchanged.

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
