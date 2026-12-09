# Desktop resource recovery before the r3 freeze

## What the December 8 checkpoint establishes

The nine-file fit export completed on Oracle at 9:13:59 p.m. MST. The latest desktop pull was refused before transfer for insufficient disk. That refusal is expected under the existing 3 GB guard. The private fit archive remains on Oracle under the registered workflow.

Windows C: free space fell from **15.5 GB** to **0.96–2.3 GB**, a loss of roughly **13.2–14.5 GB**. The checkpoint reports the system-managed pagefile grew from about **17 GB** to **23.2 GB** while committed memory reached **30.6/32.4 GB**. Available RAM was **0.7 GB**. If the reported 17 GB baseline and the earlier free-space reading were contemporaneous, the pagefile explains about **6.2 GB** of the drop. Roughly **7.0–8.3 GB** then remains unattributed. Process memory and pagefile allocation support desktop resource pressure, but do not identify the remainder or establish server pressure. The report shows the export was rejected before staging on the desktop. Do not attribute the unexplained change to the research archive without measured evidence.

## When DJ returns

1. **Check before changing anything.** Run the resource probe from a review checkout using the command below. Save its JSON to an approved private local location if a before/after comparison is needed. Inspect the task state. If it is running, allow it to finish before disruptive maintenance.
2. **Relieve desktop pressure with the owner present.** Ask DJ to save work and close only applications they identify as expendable. Re-measure available physical RAM, committed bytes, system commit limit and pagefile allocation. If the owner authorizes a Windows reboot and no registered task is running, allow the reboot and sign back in so the interactive task can run. Windows manages the pagefile and may retain its allocation. Verify disk space after login rather than assuming a reset. Keep the pagefile settings, archives, databases, ledgers, exports and receipts intact.
3. **Resume the normal schedule.** The existing task polls every 15 minutes. The optional resume command requests one run of that same task if its verified action is ready and the original time and resource gates are still satisfied. It will wait for recovering resources for up to the specified limit. It leaves an existing running task alone. If the registered task differs from the published absolute Python/script action, wait for its ordinary tick and verify the installed task with Claude. Do not modify task identity to satisfy this helper.
4. **Confirm actual intake.** A task start request is not a completed pull. Look for the regular `pulled` event with the verified file count, the `fit/VERIFIED` marker, and a clean task result. Use the scheduler's existing manifest and nine-file checksum verification. Once calibration arrives, verify all eight frozen-artifact receipts. If the desktop remains below the guard after apps are closed, keep retrying through the existing task without deleting data or lowering the gate. A separately authorized storage relocation would need its own filesystem and scheduler review.

### Executable commands for Claude

From a separate checkout of the review commit, use the existing desktop interpreter. Substitute the actual review checkout path. The automation root shown below is the one published in the status record. The helper reads the pinned registry in the existing automation root and compares the action it observes against that root. It does not write to that checkout or change the scheduler.

```powershell
$Desktop = Join-Path $env:USERPROFILE 'kalshi-bot-dev'
$Python = Join-Path $Desktop 'venv\Scripts\python.exe'
$Probe = 'C:\path\to\review-checkout\scripts\sledgehammer_desktop_recovery.py'
& $Python $Probe --desktop-root $Desktop
```

If a previous JSON sample was saved privately, pass `--compare <path>` to show the change in free disk, pagefile allocation on the research volume, and remaining unattributed disk loss. Values are in bytes. The grouped process list reports private bytes as a memory-pressure clue. It excludes command lines and stays local.

After the owner frees resources, Claude can optionally request the task once:

```powershell
& $Python $Probe --desktop-root $Desktop --resume --wait-minutes 20
```

The probe requires at least **3 GB free disk**, the existing **0.6 GB** mandatory-freeze physical memory floor, and **0.6 GB** of current commit headroom before it requests a run. Existing scheduler checks for the transfer, stage ordering, model freezes and Engine C remain authoritative. A blocked explicit resume exits with code 2. No restart, forced process exit, cleanup, drive move or pagefile setting change is performed.

## Deadline

Calibration rolls over **Dec 9 at 9 p.m. MST**, with the first expected export check around **9:11 p.m. MST**. Aim to have the fit already verified and the desktop logged in before calibration closes. Claude's checkpoint estimates the eight mandatory freezes should have inputs before **Dec 9 at about 11 p.m. MST** to leave a working margin. The hard prospective boundary is **Dec 10 at 3 a.m. MST**. Late freezes are void. The December 11 evaluation remains scheduled after **7 a.m. MST**, conditional on verified prerequisites. Engine C is a development diagnostic and runs after the eight mandatory jobs under its existing resource policy. No new scheduled task or competing workflow is needed.
