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

## Update 2026-12-06 04:45Z — projection, expansion steps, test folders, retention

### Projection (measured journal growth 2.03 GB/day + collectors; planning rate 2.3-2.6 GB/day)
| Date (UTC) | Free (approx.) | Consequence |
|---|---|---|
| Dec 6 04:40 | 14.5 GB | CRITICAL alert sent |
| Dec 7-8 | ~10 GB | installer gate (10 GB) blocks 8768/collector installs; BLOCK alert |
| Dec 10 | ~5 GB | EMERGENCY alert; freeze window (exports ~0.3 GB each, OK) |
| Dec 11 | ~2-3 GB (minus ~1 GB lifecycle temp swings) | prospective export at 14:10Z still fits (floor lowered to 1 GB) |
| Dec 11 late - Dec 12 | ~0 | **disk full: journal writes, collectors and 8768 fail** |
No training runs on Oracle; desktop training needs < 1 GB on the desktop (12.8 GB free).

### Option A — grow the boot volume to 200 GB (owner, OCI console, ~5 minutes)
Not verifiable from the server (no OCI API credentials on either machine), so please check eligibility first:
1. cloud.oracle.com -> region **US West (Phoenix)**.
2. Eligibility: *Billing & Cost Management -> Subscriptions*: "Free Tier" accounts cannot create charges at all (a resize
   beyond the free limit is refused, not billed). On "Pay As You Go", open *Storage -> Block Storage* and add up, in every
   compartment, **Boot Volumes + Block Volumes** (also glance at Backups, which have their own limited free allowance). Always Free covers **200 GB of boot + block volume storage in total** (check the current terms in the console); this instance's
   boot volume is 150 GB today, so 200 GB is free only if nothing else uses the remaining 50 GB. If the total would exceed
   200 GB, stop: that is a paid change.
3. *Compute -> Instances -> instance-20261029-2241 -> Boot volume -> (open it) -> Edit*: **Volume size 200 GB**, leave
   performance unchanged, **Save**. Online; no reboot; data untouched.
4. Tell DJ/an agent "resized". Server side (online, already verified installed): `sudo /usr/libexec/oci-growfs -y`
   (rescans the disk, grows partition sda3 -> LVM PV -> root LV -> XFS). Expected free space ~+50 GB. The monitor then
   sends one "STORAGE RECOVERED" message.

### Option B — delete the retired 44 GB database (owner approval required)
Fully verified twice (see above). Frees 44 GB (~2.5 weeks). Single verified copy on the desktop unless a USB/cloud
second copy is provided first.

### Old test folders (4.2 GB) — NOT recommended for deletion yet
`lifecycle-isolated-test/20261119T182939Z` and `opening-baseline/20261119T194858Z`: a code copy, result/status JSON and a
2.1-2.2 GB `snapshot.db.gz` each (Nov 19 isolated lifecycle test and opening baseline). Not open by any process, not in
cron or systemd. Whether the snapshots hold rows absent from the retired DB / live journal cannot be proven without
decompressing ~10 GB each, which neither machine has room for now. Revisit after option A or B.

### Sustainable journal retention (proposal; first run needs owner approval)
1. Monthly, archive closed-market `predictions` rows older than 60 days to a checksummed off-box file (same export ->
   SHA-256 -> full re-read verification procedure as the retired DB), keeping all settled outcomes and model registries.
2. Delete those rows in batches of <= 10,000 at nice 19 between quarter-hour openings; let SQLite reuse freed pages (no
   VACUUM: it needs 2x space). Growth then plateaus at ~60 days x 2 GB = ~120 GB, so option A or a retention period of
   ~30 days is needed for long-term fit on a 200 GB volume.
3. Requires an 8768 read-path review (market-history and learning jobs must not need the archived rows) and a guarded,
   reversible first run.

## EXECUTED 2026-12-06 05:24Z — owner-authorized removal of the retired database

Owner constraint (permanent): **no Oracle Cloud console access** - storage remedies must be SSH-only (option A above is void).

Pre-deletion checks (all passed): exact path `/home/opc/kalshi-ai-trading-bot/data/signals_monitor.db`; size 44,042,100,736 and
mtime 2026-11-19 02:32:30Z unchanged; **full source re-hash 05:23Z = `a2b2e0f1...6178`** (= archived hash); desktop archive
re-hash `80f42c71...5504` (= recorded); full decompression verified 2026-12-05 and 2026-12-06 03:57Z; `-wal` 0 bytes; no open
handles; `kalshi-signals.service` disabled/inactive since Nov 19 (no reverse dependencies, no cron/timer references); the retired
`kalshi-learning.timer` (enabled, OnBootSec=2min, would copy this file into /home/opc after a reboot) was **disabled**; after
deletion its read-only open can no longer recreate the file. Removed only the database, its empty `-wal` and its `-shm` index.
A 0-byte `signals_monitor.db.dashboard.lock` (Oct 30) remains.

Result: free **14.39 GB -> 58.43 GB (+44.04 GB)**; all 8 services active, 8768 `/readyz` 200, 8770 200, all 12 sources fresh,
automatic "STORAGE RECOVERED" Telegram sent. Recorded in `~/dual-ai-alerts/OPS_CHANGES.log` and
`ops/retired_signals_monitor_20261206.sha256`. Desktop archive files set read-only (not under OneDrive).
Second independent copy: not made (desktop 12.8 GB free cannot hold a second 9.4 GB copy safely; placing it back on Oracle is
possible later if the owner wants redundancy at the cost of ~9.4 GB of runway).

Runway: ~58 GB at ~2.0-2.5 GB/day (journal) -> WARN (20 GB) around Dec 21-25, full around Dec 29-Jan 2. Everything except the
8768 journal is small or self-pruning (collector DBs 14/7-day retention ~3.5 GB, deploy releases 0.5 GB, backups 0.6 GB,
journald 0.1 GB). **The lasting fix is journal retention** (procedure above): needs an 8768 read-path review, an archive
destination (the desktop has ~12.8 GB free), and owner authorization for the first run. Must be done before ~Dec 20.

### Journal composition (cheap sampling, 2026-12-06 05:30Z; newest 2,000 rows per table, no scans)
`predictions` 940k rows x ~31 KB = ~29 GB (the dominant consumer; ~2 GB/day); `feed_observations` 5.0M x 0.7 KB = 3.7 GB;
`scalp_book_observations` 1.7 GB; `btc_engine_predictions` 1.4 GB; the rest < 0.5 GB each (remaining file size = indexes and
overflow pages). Retention design input: archive-then-slim or archive-then-delete `predictions` payloads older than 60 days
(r3/BIDSHADOW-2 windows and anything newer must be untouched), after an 8768 read-path review and owner authorization.

## 2026-12-06 19:30Z — journal retention design: read-path inventory (no deletion performed)

Runway: about 57 GB free at about 2.0–2.5 GB/day, so the 20 GB warning arrives around Dec 21–25.

**What blocks the obvious remedy:**
- `VACUUM` of the 61 GB journal needs roughly the database's size in temporary space, and only 57 GB is free. It is not possible.
- Deleting or slimming rows without VACUUM still stops growth: SQLite puts the freed pages on its freelist and reuses them for new rows. The file stops growing instead of shrinking.

**8768 code that reads old `predictions` rows** (`src/signals_display`), so plain deletion would change production outputs:
- `reliability.py:78,143`: every official settled prediction's payload (reliability diagrams).
- `learning.py:128,173,252`: learning datasets built from prediction payload projections.
- `monitor.py:3467,3489`: accuracy statistics over all UP/DOWN predictions (`json_extract(payload,'$.estimate')`).
- `monitor.py:3866–3873`: first prediction per (mode, ticker) and its payload.
- `opening_research.py:226,924`, `research_slice.py:116,125`: per-ticker research reads.
- Only recent rows: `monitor.py:2489,2659,3542,3564`, `scalp_paper.py:198`.

**Proposed procedure** (needs owner authorization for the first run; nothing has been run):
1. Archive: stream `predictions` rows older than 60 days, with full payloads, to a compressed, checksummed off-box archive on the desktop. Verify it by full decompression and a row-count and hash comparison.
2. Inventory: list the payload fields each reader above uses. Run a parity test that runs every reader on a journal copy before and after slimming; outputs must be identical.
3. Slim in place: replace each archived row's payload with the reader-field projection, in small batches at night outside the opening windows. Payloads average about 31 KB; an estimated ≥90% of the bytes become reusable freelist pages. There is no VACUUM and no table rebuild.
4. Monitor: the ops timer shows journal growth flattening while the free space stays unchanged (pages are reused).

**Owner decision needed** (when convenient, before about Dec 20): authorize steps 1–3 once the parity test passes. Until then the ops monitor keeps warning at 20/15/10/5 GB, and no automatic deletion exists.
