# ROAD 94 — command 90270 recovery audit (system clock 2026-12-19 04:20 UTC)

All figures below were read from files or processes at the time of the check. Nothing is estimated.

## Execution history
- Last substantive scheduler execution: P0-09 (PR #43 CI verified), 2026-12-17.
- After that, about 267 ticks logged "Nothing executed": no READY task had a `next_action`, so the scheduler had nothing to run.
- P0-10 through P0-20 and P0-23 completed earlier. P0-12 and P0-21 to P0-27 are BLOCKED on owner decisions.

## Collectors (restarted this session, process ids are the ones I launched)
- Root cause of the earlier outage (Dec 14–17, and again after 01:11 UTC Dec 18): the venue collector was started from a shell session that ends, and it died with that session. The Coinbase service crashed on an OS file-lock error (`PermissionError` from `os.replace` on its status file) because its writer had no error handling.
- Fix committed `9ac5290`: the status write retries a transient lock and never kills the service. Tests `tests/test_crossmarket_status_lock.py` plus existing `tests/test_crossmarket.py`: 7 passed, exit 0.
- Restarted detached: xvenue PID 11096; Coinbase PID 27256. At the time of check: Bitstamp, Kraken, OKX and Coinbase fresh (under 4 s). Binance.US had no new row yet (last row about 27 h old): not resolved.
- Supervisor (PID 7804), recorder (PID 12252) and training scheduler (PID 16680) started 21:12 MST on Dec 18.

## Kalshi recording
- 78+ files. Eligible-marker files cover Dec 14 02:24 UTC and Dec 17 18:32 UTC onward.
- Gap: the file starting Dec 18 00:32 UTC has only 123 bytes; the next file starts Dec 18 18:02 UTC. About 17.5 hours with no Kalshi records. Cause not established from logs in this pass.

## Protected windows and eligibility
- The eligibility marker `training_eligible.json` lists 11 files. Each was checked against `protected_windows.json`: none overlaps a protected window. The Dec 14 02:24 file lies in the unprotected gap 00:00–04:00 UTC.
- The December 17 18:00 UTC boundary has passed. Files before it remain protected and are not eligible.

## Training — why nothing fits
- 680 status files written; the latest 200 all `awaiting_data`; `fitted` is false in every one.
- Root cause: `research_road90_labelled_loader` takes probability rows at the 15 s label horizon (`LABEL_HORIZON_S = ASK_RISE_WINDOW_S`). The only shadow records with an engine id and probability (`neural_engine_c`, 1,778 rows) are all at the 180 s horizon. Zero rows match, so the fit is never reached.
- Not changed: lowering the horizon or relabelling would alter the registered protocol. This needs an owner decision or a new registration.

## Shadow worker
- Not running in this pass (`research_road90_shadow_pass.py` not found in the process list). Its last heartbeat before this pass was Dec 17 01:07 UTC. Not restarted here: a restart would run without a registered horizon fix.

## Telegram
- `telegram_send_log.jsonl`: one entry (message 12, aggregate scorecard, Dec 12, ok). No qualified prediction has been sent; the gate remains closed.

## Codex
- Latest Road 90 branches include `origin/codex/road90-90246-settlement-readiness` (f4a010d, Dec 17 00:47 UTC). Not integrated in this pass. The only "#39" commit in history is an unrelated March 2026 production change and was not integrated.

## Still open
- Binance.US collector freshness; Kalshi gap cause; training horizon decision (owner or new registration); shadow worker restart under a registered horizon; Codex integration; ledgers for BUY, SELL, FIRST 6, FINAL 5 and MASTER; decomposing the 30 undecomposed queue tasks.
