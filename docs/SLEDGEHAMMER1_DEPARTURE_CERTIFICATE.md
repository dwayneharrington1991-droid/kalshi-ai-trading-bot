# SLEDGEHAMMER — departure readiness certificate (2026-12-07 ~01:10Z)

Owner away Dec 7–11. Manual trading only; no automatic orders; experimental BUY alerts paused; the Oracle console is not used.

## Production, verified live at 2026-12-07 00:56Z

| Item | State |
|---|---|
| 8768 | `ebc02cd` (363a4af + exact-parity CPU repair) HEALTHY, healthz 6 ms. Model b50b9dc30f6d664c, threshold 0.55, port 8768. CPU 66% → 27% (fresh-process caveat; day-1 re-measure scheduled). |
| 8770 | `c41eddd` PAPER/SHADOW, live trading disabled, no BUY kinds enabled. BIDSHADOW-2 ARMED. MASTER identities verified (mom `847121ae…`). |
| Services | Collectors (orderbook, xvenue, derivatives, crossmarket), alerts, scalp, account and Telegram: all active. |
| Data | 12/12 sources fresh. Journal, orderbook, depth, MASTER and BIDSHADOW-1 writes are 0–1 s old. Collector throttling 8.6%. |
| Storage | 55.9 GB free (OK), about 18 days to full at current growth. Journal retention needs owner authorization before about Dec 20. |
| Telegram | WATCHDOG notices SENT (8768 and 8770 install results). Health reports at 01:00 and 13:00 UTC. |
| Desktop | `SledgehammerDesktop` every 15 min, last result 0; pushes status every tick (2.7 GB RAM free at the check). |
| systemd 209 defect | Fixed on the 8770 install unit. 0 units use `append:` output. The only failed unit is the retired `kalshi-learning` (Nov 12). |

## Job inventory

**SCHEDULED** (persistent schedulers; no chat session needed):

| Job | When | Notes |
|---|---|---|
| r3 fit export (Oracle exports timer) | after 2026-12-09 04:10Z | completion marker, checksummed |
| r3 calibration export | after 2026-12-10 04:10Z | |
| Desktop pull + full re-verification of each phase | every 15 min after phase maturity | bounded transfer, receipts |
| **8 bid/joint freezes** (d3/5/10/15) | 12-10 04:10Z – deadline 10:00Z | run first; 0.6 GB floor; measured 34 MB peak; a late freeze is void |
| Engine C examples (4) | after the freezes | 1.5 GB floor |
| Engine C compare (2; torch venv) | after the examples, before 12-10 10:00Z | measured floor about 3.5 GB; runs only if the desktop has that much free, otherwise MISSED (calibration diagnostic only, never blocks the freezes) |
| r3 prospective export | after 2026-12-11 14:10Z | |
| r3 evaluations (8 + exit study) → `research_r3/results/REPORT.md` + Telegram | after 2026-12-11 14:00Z | registered metrics only; 85% stated only if both lower 95% bounds pass |
| BIDSHADOW-2 recording | 2026-12-12 00:00Z – 12-14 00:00Z | ARMED; ops containment guard stops it automatically if 8770 goes stale |
| 8768 day-1 performance re-measure | 2026-12-07 20:33Z | `ops/perf8768/day1.json` |

**RUNNING:**
- Ops monitor: storage levels, self-heal (max 3 restarts per unit per 6 h), freshness and throttling checks, health reports.
- MASTER v1 recorder rows (identities frozen until 12-17 18:00Z).
- BIDSHADOW-1 to 12-08 00:00Z.

**READY** (inputs exist; an agent needs to run it):
- **MASTER v1 automation, built and tested; deploy between 2026-12-11 ~14:30Z (after the r3 evaluation finishes) and 2026-12-15 08:10Z.**
  - Code: branch `feature/master-v1-automation` (`ce63514`), not merged into the live desktop tree or Oracle so r3 cannot be affected.
  - It adds a second study instance of the existing schedulers with its own data folder, lock, export state and status file. Per head it builds the feature packet, then executable labels, then freezes (before 12-16 14:00Z) and evaluates (after 12-17 18:00Z).
  - Smoke-tested: the registry and f53da14 fingerprints verify on both the desktop and Oracle.
  - Runbook (about 10 minutes):
    1. Merge the branch after its CI passes.
    2. Oracle: copy `scripts/sledgehammer_ops.py` to `~/dual-ai-alerts/ops/`, then `mkdir ~/dual-ai-alerts/research_exports/master_v1` and copy the adopted registry JSON there as `registry.json`.
    3. Desktop: the working tree picks up the merge; the next tick launches the MASTER instance.
- MASTER v0 prospective scoring. The window ended 12-07 00:00Z; offline, assigned to Codex.
- Codex `436cb16` 8768 cache scoping. Merged on the dev branch, not installed: it changes outputs (asof count, non-dict payloads), so it needs its own guarded upgrade later.

**BLOCKED:**
- **BIDSHADOW-2 evaluation:** after 12-14. It needs the immutable ledger-snapshot runbook (Codex).
- **Journal retention:** needs owner authorization (procedure in `SLEDGEHAMMER1_STORAGE_PLAN.md`).

**PROPOSED** (not scheduled; need pre-data adoption):
- joint-temporal GRU (fit from 12-18)
- liquidity-tail exits (prospective 12-22/23)
- causal pressure study
- Engine C streamed-trainer study
- Engines A, D, F, G, H, I, J and K: no registered fit; see the engine table in STATUS

## Known minor issue
- `kalshi-paper-trader` (paper-only test engine) restarts on an occasional `database is locked` read: 10 times in 24 h, auto-recovers in 15 s. It is not part of any study or alert path, so it was left unchanged before departure.

## Resume
Submit **ROAD TO EIGHTY-FIVE**. The newest sections of `docs/SLEDGEHAMMER1_STATUS.md` and this file are the exact state. First actions on return:
1. Read `research_r3/results/REPORT.md` (after 12-11 14:00Z).
2. Build the MASTER v1 automation before 12-15 08:10Z.
3. Decide on journal retention.
