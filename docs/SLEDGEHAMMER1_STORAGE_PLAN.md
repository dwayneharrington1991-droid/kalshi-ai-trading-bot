# SLEDGEHAMMER storage plan (for owner approval) — 2026-12-06 04:00Z

Nothing in this plan has been executed except monitoring. **No data has been deleted.** Every deletion or cloud change
below needs separate, explicit owner approval.

## Current measurements (Oracle, 2026-12-06 03:26-03:55Z)

| Item | Size |
|---|---|
| Root filesystem `/` | 133 G total (LVM `ocivolume-root` 132.9 GiB on a 150 GiB boot volume, fully allocated) |
| Free | 13.6-14.7 GB (swings ~1 GB while the 8768 lifecycle job writes temporary files) |
| Live 8768 journal `kalshi-preview-upgrade/logs/upgraded-live-8768.db` | 61.2 GB (+ WAL 10 MB); +1.47 MB/min measured over 60 s (~2.1 GB/day); +129 MB 02:12-03:12Z |
| Retired journal `kalshi-ai-trading-bot/data/signals_monitor.db` | 44.04 GB |
| Collector DBs (`dual-ai-alerts/`) | 5.1 GB total (orderbook_research 3.4 GB, 14-day / 7-day self-pruning) |
| Old test trees | `lifecycle-isolated-test` 2.1 G, `opening-baseline` 2.1 G, `kalshi-backups` 0.6 G |
| systemd journal | 105 MB |

Installer gate: deploy/collector installers refuse below **10 GB (10240 MiB)** free. At ~2 GB/day the gate is reached in
roughly **2 days** and the disk is full in roughly **6-7 days** (the monitor now measures the rate continuously and
reports days remaining).

## Retired database — verification record

- Source identity: `/home/opc/kalshi-ai-trading-bot/data/signals_monitor.db`, 44,042,100,736 bytes, mtime
  2026-11-19 02:32:30Z (unchanged since hashing; `source_stat.txt` records the same size and mtime).
- Source SHA-256 (server-side, computed on Oracle): `a2b2e0f13aeda46195c64265d9dce7321d04a372b07de24ef3da9cd131406178`.
- Compressed archive: `C:\Users\dj_he\kalshi-bot-dev\archive\signals_monitor_20261205\signals_monitor.db.gz`,
  9,398,986,857 bytes, SHA-256 `80f42c71f233630854b59958b981c3d9e24bf697e4cf9cf5eaa29b9462f25504` (re-hashed
  2026-12-06 03:53Z: identical).
- Full verification 2026-12-05: `gzip -t`, full decompression, decompressed SHA-256 equal to the source hash
  (`ARCHIVE_VERIFIED` in `archive\archive_20261205.log`). A second full decompression check started 2026-12-06 03:54Z
  (`archive\reverify_20261206.log`).
- Not in use: no process has it open (`/proc/*/fd` scan); `-wal` is 0 bytes (no uncheckpointed data), `-shm` is an
  index only; its only reference is the old `kalshi-signals.service`, **disabled** and inactive since 2026-11-19
  02:32:53Z (23 s after the file's last write). The 8768 watchdog relaunches the live server from its own saved argv
  (live journal), not this unit.
- Recovery: copy the `.gz` back, `gunzip -c signals_monitor.db.gz > signals_monitor.db`, check
  `sha256sum signals_monitor.db` = the source hash above.
- **Second independent copy: NOT available.** The desktop C: drive has ~12-13 GB free (no room for a second 9.4 GB
  copy) and no other drive is attached. Options needing the owner: a USB drive, OneDrive/other personal cloud, or OCI
  Object Storage (Always Free includes 20 GB; uploading private data to a cloud service needs approval).

## Options (owner decides)

1. **Delete the retired 44 GB original** after a second copy exists (or accepting a single verified copy). Frees
   44 GB -> ~3 weeks of growth. Lowest effort; needs explicit approval.
2. **Grow the boot volume to 200 GB** in the OCI console (Always Free covers 200 GB total of boot + block volumes if
   no other volumes exist - please confirm in the console; otherwise it is a paid change). Then Claude runs
   `growpart`/`pvresize`/`lvextend -r` online (+~40 GB). Needs owner console action and approval.
3. **Remove old test trees** `lifecycle-isolated-test` and `opening-baseline` (4.2 GB) after archiving them to the
   desktop. Small but immediate; needs approval.
4. **Sustainable journal retention (engineering, no approval needed to design; approval needed to delete rows):**
   the 8768 journal grows ~2 GB/day without retention. Proposal: monthly off-box archive of closed-market prediction
   rows older than 30 days (export + checksum + verify, same procedure as above), then delete those rows in small
   batches and let SQLite reuse free pages (no full VACUUM - it would need 2x space). Requires an 8768 code review
   and a separately approved first run.

Recommended order: 1 (or 2) now, 3 optional, 4 as the long-term fix.

## Automatic protection now installed

`kalshi-sledgehammer-ops.timer` (8 runs/hour): thresholds WARN 20 GB / CRITICAL 15 GB / BLOCK 10 GB (writes
`~/dual-ai-alerts/ops/STORAGE_BLOCK`) / EMERGENCY 5 GB, one Telegram notice per level change plus a 12-hour reminder
at CRITICAL or worse, 1 GB hysteresis. Automatic mitigation removes only `/tmp/sledgehammer-ops-*` scratch files older
than 2 days. It never deletes databases, journals, exports, archives or research records.
