# ROAD 94 — 90286 Appendix C: live FLIP intelligence (research only, not actionable)

All numbers below were measured on this machine on 2026-12-19/20 UTC. Nothing here is a predictive claim. Outcome
rows are descriptive, unvalidated and unfrozen.

## 1. Why the recorder showed zero low-price observations (answered, not assumed)

- The first 39,265 quote rows were taken in the first 10 minutes after a restart, when markets sat near 50 cents. The
  zero count described that window, not the market.
- Audit of one complete recording, `ws_1797718383.jsonl.gz` (2,653,081 records; script kept in the session scratchpad):
  - dollar units: 0 violations; minimum executable ask 0.002 for both sides;
  - time remaining: 0 states outside [0, 900) s;
  - YES/NO mapping check against raw snapshot levels: 0 mismatches, but on only 4 snapshots (Kalshi sends one snapshot
    per subscription, so the direct check is thin; the mapping rests on the repo's documented convention);
  - observed executable-ask states per band (UP / DOWN): 0–1c 7,659 / 48,801; 1–2c 22,029 / 32,827; 2–3c 22,888 /
    45,539; 3–5c 48,497 / 70,960; 5–10c 245,707 / 186,259; 10–15c 72,424 / 27,086; 15–20c 72,374 / 9,217; above 20c
    1,881,048 / 1,951,937.
- Live feature rows exist: 687 in `flip_specialist_features.jsonl` (436 UP, 251 DOWN; asks 0.002 to 0.20).

## 2. Defects found and fixed

| Defect | Effect | Fix | Commit |
|---|---|---|---|
| Kalshi recorder stopped at 23:16 UTC (supervisor process gone; no restart) | every monitor blind ~2 h | supervisor relaunched (`research_road90_ws_supervisor.py`); recorder writing again | operational, no code change |
| Tail decompressed a whole hour and held every record in one list | V0 173 MB, feature recorder 585 MB | streamed in 1 MiB chunks; work capped at 4 MiB per step; file closed between steps | 2430126, ea76462 |
| Each event copied the 30 s tape and rebuilt times, even with no low-price state | ~400 records/s against a ~700/s feed; heartbeats stopped | tape built only for states that will be recorded; close time cached | f51180d |
| Duplicate `refused_lag` key in heartbeat merge | feature recorder crashed at its first heartbeat | renamed to `refused_catchup`; heartbeat failures are logged, not fatal | aa48f25 |
| Feature recorder had no lag guard | catch-up states could be written as prospective | refused if older than 30 s (V0 rule) | f51180d |
| `FileNotFoundError` when a `.partial` is renamed mid-scan | eligibility scheduler crashed 23:17 UTC | file treated as not eligible this run; re-checked next run | (this commit) |
| `rss_mb` returned None on Windows (wrong struct size) | memory budget could not be measured | PROCESS_MEMORY_COUNTERS_EX; test requires a positive value | (this commit) |
| Wrong interpreter (base Python 3.12 lacks numpy and tzdata) | feature recorder and V0 crashed on start | run under the venv | operational |

## 3. Memory (measured, working set)

| Process | Before | Now | Peak since restart |
|---|---|---|---|
| V0 monitor | 173 MB | 34 MB | 87 MB |
| Feature recorder | 585 MB | 55 MB | 134 MB (during catch-up) |
| Shadow scorer (historical, one run) | system cancelled earlier | running | 183 MB after 8.5 min |
| FLIP supervisor | — | 17 MB | — |

Free system memory was 2.1 GB at the last check. Budget is 256 MB per process (`ROAD90_MEMORY_BUDGET_MB`); over budget
the monitor prunes expired markets and collects garbage, and logs `memory_over_budget`.

## 4. Live incremental outcome scoring (implemented and running)

- Every recorded low-price decision (ask ≤ 0.20, one per second per market and side) is scored at 5, 10, 15, 20, 30, 60
  and 120 s from its executable ask, using the first executable bid observed at or after decision + horizon.
- Statuses kept separate: `scored`, `late_gap` (quote more than 5 s after the horizon), `beyond_expiry`,
  `no_observation_before_close`. Pending decisions are held in memory only; decisions pending at a restart are never
  filled in.
- Fees are NOT included: the KXBTC15M fee multiplier is not verified in the code. Slippage 0.005 per fill (owner's
  primary, 90281) is recorded beside the gross move.
- Ledger at 01:54 UTC: 787 outcome rows: 719 scored, 64 no observation before close, 34 beyond expiry. Scored by side:
  DOWN 712, UP 7 (UP states at or below 20c have been rare since the restart).
- Descriptive only (not a result): DOWN mean gross move is −1.0 to −1.5 cents at 5–30 s and −3.0 cents at 60 s, with
  25–40 of 100–160 scored decisions per horizon above zero. Sample too small and window too short to support any claim.
- Feature rows written by recorder versions before the outcome scorer existed (before 01:41 UTC) have no outcome rows.
  They are reported as unscored, not scored retrospectively.

## 5. Supervision (implemented; running)

- `scripts/research_road90_flip_supervisor.py` (tests: 9 passing, fake processes). Every 60 s: process identity by
  command line and parent PID (launcher and child are one worker); heartbeat freshness (stale after 300 s); duplicates
  stopped by PID, keeping the oldest root; stale or dead workers relaunched; more than 3 relaunches in 15 min reported
  as `blocked`, not looped. Stop file `~/.kalshi-research/STOP_FLIP_SUPERVISOR`.
- First passes: both workers `ok`, one root each, heartbeats 8–45 s old. No duplicates.

## 6. Learning (not fitted; exact requirements)

- The four PR #49 specialists are not fitted. The fit gate in `research_road94_flip_intelligence.py` needs at least 5
  markets per class among usable rows (`MIN_CLASS_MARKETS`). The live scored set does not yet meet this for both sides
  (UP has 1 scored decision).
- Registered fit, calibration and prospective windows (owner authorized, 90281) are NOT yet registered. Fitting before
  registration would break the freeze rule, so no fit was done. Next step: register the windows in the cohort registry
  before any fit, using only data after the protected boundary (Dec 17 18:00 UTC).

## 7. Telegram (verified state, nothing sent)

- FLIP WARNING is refused by kind under the 2026-12-02 policy (`docs/ROAD94_P0-15_TELEGRAM_READINESS.md`). Owner decision
  is still required. No FLIP warning, and no unvalidated call, was sent.

## 8. Still open

- Historical shadow scorer: one run in progress at 01:55 UTC (peak 183 MB). Its resumable checkpointing is not built.
- Kalshi packet: not completed in this pass.
- Queue entries in `docs/ROAD_TO_90_EXECUTION.md` were not updated for this pass.
