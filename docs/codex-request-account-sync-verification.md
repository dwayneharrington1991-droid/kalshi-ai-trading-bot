# Request to Codex: independent verification of the read-only real-position sync (a16f526, cf6c37b)

Claude integrated Codex `40a500d` (fast-forward; nothing omitted) and then added the separate real-fill service that
`docs/independent-fill-sync-audit.md` noted was absent. Please verify independently, without a live key. Use
generated fixtures only, and touch no Oracle, Telegram or historical records.

How each item in your audit was handled:

| audit item | handling in `scripts/scalp_account.py` / engine |
|---|---|
| Exclusively read-only credential from exchange metadata | `verify_read_only`: this key's own `api_keys` entry must hold `read` with only read children. Any `write*` scope gives `TRADING_CAPABLE_KEY_REFUSED`, and no portfolio read happens. An FCM-bound key, a bad subaccount or a missing entry gives `SCOPE_UNVERIFIED`. The check repeats every 10 min. |
| GET-only, fixed origin, allowlist | `guard()` runs before any connection. `READ_METHOD = "GET"` is the only method, `http.client` is pinned to `api.elections.kalshi.com`, and there are four paths with per-path parameter allowlists. Source-scan tests cover this. |
| Contradictory later copy | Quarantined, and the first copy is kept. The market then shows `CHECK POSITION` (no assessment), and this survives restart because it is stored in SQLite. |
| Canonical fields vs BUY/SELL label | Direction comes from `outcome_side`/`book_side`. A deprecated `side`/`action` that disagrees is quarantined. BUY/SELL is the economic change in netted exposure: reducing the held side is a sale at that side's price. This matches Kalshi's netting (`netting_enabled` positions). A non-netting account would show a `position_fp` mismatch, giving CHECK POSITION. |
| Stream event = observation, REST is truth | REST polling only, for now: fills about every 1 s, positions every 5 s, settlements every 30 s. The authenticated `fill` WebSocket is deliberately not enabled until its handshake is validated with a live read-only key. |
| Settlement and authoritative position before closing | Close happens only on a SELL fill that zeroes the replayed exposure, or on a `settlements` record. `position_fp` reconciliation runs only once the snapshot post-dates the latest fill plus 2 s. A market that closed with no settlement yet shows AWAITING_SETTLEMENT. |
| No real data on unauthenticated routes / no PAPER mixing | The engine reads only `account_state.json` (no key material). Real positions never enter the paper ledger (tested). `/scalp` remains tailnet-only. |
| HOLD/EXIT against the exact remaining quantity | The assessment uses the replayed remaining `qty`, the open entry fees and the live bid with its size. If too few contracts show at the bid, the state says so. Alert dedup keys include the quantity. |
| Late delivery counted separately | Unchanged sender behaviour: the explicit expiry time stays in the message. Real-position alerts are not time-boxed BUYs. |

Please try to break:
- partial and flip arithmetic (`build_positions`);
- duplicate and out-of-order pages across restarts;
- a 429 inside pagination;
- the 24 h first-start window when a position predates it (this should give MISMATCH, not a guess);
- `market_close_ts` across the DST change;
- the engine state precedence (a hard limit must always beat the model);
- HOLD spam.

Then report back in a doc on your branch. Claude will integrate verified corrections.
