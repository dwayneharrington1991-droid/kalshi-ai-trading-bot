# ROAD 94 — command 90275 §2: Oracle production, read-only inspection (2026-12-19 ~05:30 UTC)

Method: SSH with the existing key file (path only; no key content read or printed), host 129.146.120.195.
Only metadata queries (service states, process lists, file names and times, table names, row counts, status and outcome counts).
No writes, no restarts, no config or credential reads, no message text read. Telegram was not sent to from here.

## Services (systemctl is-active)
- kalshi-scalp-telegram.service: active. kalshi-dual-ai-alerts.service: active. kalshi-xvenue.service: active. kalshi-crossmarket.service: active.
- Running processes include scalp_notify.py (12+ days), smart_scalp_service.py, scalp_account.py, paper_trader.py, orderbook_service.py, xvenue_collector.py (16 days), derivatives_collector.py, crossmarket_service.py (19 days), the public signals server, and dual_ai_alerts.py --release (14 days).

## Data freshness
- crossmarket.sqlite3 and orderbook_levels.sqlite3 were written within the last minutes (05:23–05:28 UTC).

## Telegram send database (sent.sqlite3, live; written 05:24 UTC)
- deliveries: SENT 2,499; POLICY_SUPPRESSED 1,532; last at 2026-12-19T05:30:08Z.
- minute6_deliveries: SENT 966; POLICY_SUPPRESSED 1,519; last at 05:21:06Z.
- first6_deliveries_log: SENT 1,532; last at 05:15:14Z.
- sent: 9 rows, all SENT. Older backups sent.backup-*.sqlite3 (Nov 22–Dec 5) are kept.

## Descriptive production outcome counts (NOT validated accuracy)
- MINUTE-6: 2,020 rows WAIT (no call); 465 called (240 DOWN, 225 UP). Joined to minute6_outcomes: 464 called rows, 414 agree (89.2%). The scoring definition was not re-verified against the registered protocol. The historical 31/33 figure in the handoff is a separate report.
- FIRST 6: the table's direction column reads WAIT for 2,482 of 2,483 rows (one DOWN), so it cannot score calls from this table. The published FIRST 6 calls are in the first6_deliveries text, which was not analysed. No FIRST 6 accuracy is claimed.

## Findings to act on
- Disk on the root volume is 85% used (22 GB free).
- The production send path is active and continuous. Do not change it from research work.
