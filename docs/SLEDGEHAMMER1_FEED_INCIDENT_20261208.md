# December 8 Smart Scalp heartbeat incident

All displayed times are MST. The server-log window spans December 9 04:08–04:32 UTC.

| Time | Evidence |
|---|---|
| 9:13:59 p.m. | Claude's published server checkpoint at `995aca3` reports a successful first fit export. It lists nine checksummed files and the exact r3 registry/code. The export notification was dropped once as stale and requeued. |
| 9:19 p.m. | The owner received SCALP SERVICE / FEED DOWN. The sender issues that notice when `scalp_latest.json` is missing or is more than 60 seconds old. That is evidence of a publication heartbeat problem. It does not identify an exchange outage or the host bottleneck. The alert's enqueue time and displayed age are needed to infer the publication gap. |
| 9:26 p.m. | The owner received the completion notice. Its delivery time is distinct from server completion. The scheduled task also normally checks at :26, so the unit journal should be checked for any follow-on activity. |

Root cause remains unconfirmed pending the server evidence below. The notification timing alone does not establish concurrent export contention. A CPU scheduling delay, cache/writeback pressure after the export, a SQLite reader or checkpoint delay, memory pressure, a service exit, and a stalled quote/feed loop all remain distinguishable hypotheses. The reported low disk and pagefile growth were on the Windows training machine. They blocked the desktop pull and are not evidence that Oracle had memory pressure. The 04:35 UTC checkpoint recorded 3.7 GB available on Oracle, which is a later sample. BIDSHADOW-2 was armed with an empty ledger, before its start, and its recorder was ineligible to write then. The December 4–5 full-ledger/GIL incident is a documented earlier root cause, not a finding for this alert.

The current exporter runs in its own oneshot unit, reads the journal with `mode=ro`, writes research outputs outside live databases and has a 700 MB cgroup ceiling. Read-only SQLite use can still delay WAL checkpoint reclamation, and disk reads and page cache are shared. Its existing nice and per-process I/O settings alone do not give live sibling units a relative CPU and I/O priority. This proposal adds work-conserving cgroup weights and accounting to the exporter only, with no hard CPU cap or new memory threshold. It also records wall time and CPU time for each stage in the unit journal. The timer, retry limits, file and cohort semantics, model, 8770 recorder, prediction engine and notification gates are outside this change.

The watchdog previously told the owner a restart succeeded even when `systemctl restart` returned an error. The repair reports a failed request explicitly, and a successful request as awaiting confirmation. A later health tick logs `self_heal_recovered` only after the unit is active and measured sources have resumed publishing after the restart request. The existing restart rate limits remain in effect.

## Read-only capture for Claude

Before drawing a conclusion or changing anything on Oracle, get the private, sanitized incident timeline:

```bash
journalctl --utc --since '2026-12-09 04:08:00 UTC' --until '2026-12-09 04:32:00 UTC' \
  -u kalshi-sledgehammer-exports -u kalshi-smart-scalp -u kalshi-scalp-telegram \
  -u kalshi-scalp-account -u kalshi-orderbook -o short-iso-precise --no-pager
journalctl --utc -k --since '2026-12-09 04:08:00 UTC' --until '2026-12-09 04:32:00 UTC' \
  -o short-iso-precise --no-pager
```

Correlate the export start, exit and publication marker with the FEED_FAILURE and DATA_RECOVERED enqueue/send timestamps and ages. Obtain the corresponding event subset from the existing ops log and any retained telemetry for collector throttling and swap or CPU/I/O/memory pressure. Look for SQLite busy/checkpoint errors, exits, OOM kills and reconnect backoff, and use timestamped quote and account-service health aggregates. Share only operational timing and errors. Exclude credentials, message contents beyond age/status, and private account/fill details. An active service now does not prove automatic recovery of this incident. If the historical series was not retained, state which causes remain unresolved.

## Guarded integration

- Test the ops revision and verify the export service unit. Preserve the existing live ops script, service definition and any installed overrides as rollback. Confirm the exporter is inactive and no critical scheduled phase is starting. Update only the related ops code and exporter unit, review effective `CPUWeight`, `IOWeight`, accounting, `MemoryMax` and controller support on the actual host. Reload the unit definitions without restarting 8768, 8770, account or Telegram.
- Do not rerun the completed fit export or change the r3 staged archive. Preserve the calibration phase and first export tick on December 9 at 9:11 p.m., the December 10 3 a.m. freeze cutoff, and the December 11 evaluation. If a guarded installation cannot be validated in time, leave the existing export schedule running and stage the change later. Do not change the desktop disk protection or delete research data.
- Observe the next normal eligible export. Capture cgroup CPU/I/O/memory stats alongside 8770 publication/quote age, account/Telegram health and SQLite errors from before export through completion and the following ten minutes. Compare to the established pre-export baseline. Verify the new phase has a checksum-matching DONE marker and stays inside its deadline. A controlled recovery test belongs on an isolated fixture. Do not force a production feed interruption.
- On degraded live freshness or deadlines, restore the previous verified unit/config using Claude's guarded process. Keep every completed export and preserve the pinned registry. The Windows pull still needs its existing disk gate to clear before the freeze. Do not declare closure based on a successful unit reload alone.
