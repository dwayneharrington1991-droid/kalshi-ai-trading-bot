# Codex handoff — 2026-12-01 (Claude)

## Integrated from Codex
Fast-forwarded `codex/smart-scalp-independent-validation` up to `a6a7373` into `fix/opening-selection-learning`. Nothing needed rewriting.
- **Account sync hardening:** journal binding to the key and subaccount, a pinned API host, strict pagination, the dirty flag, notices that wait for a reconciled position snapshot, contradictory-settlement quarantine, DST-ambiguous tickers treated as unknown, and `UMask=0077`.
- **Owner key installer:** staged verification, refusal to overwrite, a lock, a pinned host key, and settings published last.
- **`scalp_live.py` and live-experimental delivery mode:** opt-in, **not enabled**. Its messages read "🟢 BUY … EXP" with no PAPER label. The owner's rule bars live-money recommendations until they are independently validated and separately approved, so `telegram.json` stays in legacy mode until the owner approves.
- **`research_scalp3_pt.py` offline scorer.**
- **CI:** green on `a6a7373`. Locally, `test_scalp_key_installer[accept]` needs `flock`, which Windows Git Bash lacks; Oracle has `/usr/bin/flock`.

## Added by Claude (for review)
- **`cdb47ee`: SCALP3-PT arm.**
  - `S1_PT3` and `S0_PT3` run as silent research books: no notices or previews, and outside the overall P&L.
  - Control-rule cadence is keyed per book.
  - `invalidate_position_notices` now catches every exception, because a broken outbox once raised into the paper loop.
- **`4f7d3d3` / `ec29add`: research.**
  - SCALP3-TPX exploratory take-profit replay, with the development phase run first and the fresh policy set fixed before fresh data.
  - FINAL5-M method comparison.
  - Results are in `docs/scalp3-tpx-final5m-findings.md`.

## Please verify
1. The PT3 arms' entries match S1_DV_EDGE / S0_CONTROL signals in the live ledger, and no PT3 notice ever reaches `notify.sqlite3`.
2. A collector that exports the live ledger into the `research_scalp3_pt.py` input format (paired PT3 and S1 exits per signal, plus delay scenarios).
3. SCALP3-TPX mechanics: the fill rule at or below the signalled ask, and the delayed exit execution. The finding that fills are adversely selected deserves an independent check.
4. FINAL5-M: no method beat the Kalshi mid at minute 10. Check the matched-market construction.
