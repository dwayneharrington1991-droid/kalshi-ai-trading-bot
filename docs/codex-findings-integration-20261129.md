# Codex findings: integration and repairs (2026-11-29)

This is research and scoring work only. Production keeps model `b50b9dc30f6d664c` and the 0.55 threshold, with exactly two Telegram alerts per market. No candidate affects Telegram or the dashboard.

## Codex commits taken (cherry-picked with `-x`, not merged as a branch)

| Codex commit | Here | Content | Why taken |
| --- | --- | --- | --- |
| `33cac42` | `e717369` | Phase 5 identity regression checks the separately added `shadow_values` and `shadow_note` before the exact comparison. | Required once v2 shadow fields exist. Live values, probability, direction and receipts are still compared exactly. |
| `7088631` | `01ac53c` | `research_opening_sequence.py`: momentum control, causal filter bank, trajectory neighbours, fixed average, consensus, disagreement metrics, ETH/SOL ablation, chronological calibration, protected-market collision checks. | Offline only; it touches no live files. It needs a private registered capture (see below). |
| `d35340f` | `4783a7a` | Verified raw order-flow exporter; `research_trade_windows.py` checks conflicting trade IDs before trimming to the window. | Bug fix plus a stricter importer for a separate cohort. OF1–OF3 keep their own exports. |

The cherry-picks applied cleanly. Two kinds of local Windows failures are environment-only and were not counted:
- POSIX `0o700` permission checks;
- phase-5 tests that need `resource`. These fail identically on the untouched base.

## Confirmed bugs and repairs

| # | Bug | Root cause | Repair |
| --- | --- | --- | --- |
| A | NaN probability produced a NaN Brier score (Codex reproduction on `075e406`). | The report only checked `isinstance(p, (int, float))`, so NaN, inf, out-of-range values and booleans passed. | `5f55dd7`: `valid_p` requires a finite real number in [0, 1]. Invalid and missing are counted separately and excluded from paired metrics. Nothing is replaced with 0.5, and originals are untouched. Tests are parametrised over NaN, inf, −0.1, 1.2, True and "0.6". |
| B | The report described a Kalshi benchmark but computed none. | It was never implemented. | `5f55dd7`: last recorded opening quote at or before AI #1's `generated_at`, at most 5 s old, with 0 ≤ bid ≤ ask ≤ 1; P(UP) is the UP mid. Reports coverage, status counts (OK, MISSING, STALE, MALFORMED, NO_CUTOFF), median and maximum freshness, and paired n. A quote after the call is never used. Evaluation only. |
| C | Shadow locks were written about 61 s after the open. | Cron ran at +45 s, plus about 16 s of model loading and queries. The inputs were frozen at the open, but the inference was not made at opening time. | `5f55dd7`: lock-v2 records `inference_started_at`, AI #1 `generated_at`, `input_data_cutoff` and `max_input_received_at`, the flow cutoff, and the newest collector row per venue. `--watch` polls from the quarter-hour, so the lock lands seconds after AI #1's record exists. lock-v1 lines are unchanged. |
| D | Four AI #1 inputs are broken: `micro_{5s,15s,30s,1m}_liquidity_withdrawal_fraction`. | `1 − depth_now/depth_start` mixes the Coinbase top-of-book size (`depth_levels = 1`) with multi-level depth. 31–34% of live values are below −1 (minimum −230,376); the training scale is about 0.4. | v2 (`f05fcd3`, tests in `tests/test_withdrawal_v2.py`): one consistent multi-level scope (≥ 10 levels; top-of-book never enters; mixed scopes give None), first depth ≥ 1.0, last observation ≤ 5 s old by **receipt** time, and windows also require exchange event time ≤ cutoff. Bounded to [−1, 1]. Kraken 20-level book used as the fallback. Frozen beside `values`, never inside them. The model input vector is identical (tested), and historical records are unchanged. **Not deployed:** the 10 GiB disk gate blocks it. FX2 is registered to test it. |

## Opening-time classification (report `5f55dd7`)

| Class | Rule | Counts toward opening accuracy |
| --- | --- | --- |
| OPENING_LIVE | Locked ≤ 30 s after the open; AI #1 input cutoff ≤ open; newest flow row ≤ open. | **Yes** (only this class) |
| DELAYED_FROZEN | Inputs frozen at the open, locked later but before the close. | Reported separately |
| LATE | Recorded at or after the close. | Never |
| INVALID_TIMING | An input cutoff after the open, or a timestamp missing or unparseable. | Never |
| Retrospective reconstruction | Never written to the lock file (e.g. the CAND2 scorer's recomputation). | Never |

Timestamps on one audited market (`…290230-30`):
- open 07:15:00;
- AI #1 input cutoff 07:14:59.90 (max input receipt the same);
- AI #1 generated 07:15:02.72;
- Kalshi target metadata received 07:15:02.15;
- Telegram claimed 07:15:13.23;
- lock-v1 recorded 07:16:01.49, so DELAYED_FROZEN;
- settlement at the 07:30 close.

LOCK2 (`research_artifacts/lock2/spec.json`) is registered for OPENING_LIVE locks from 2026-11-29T20:00Z, with a minimum of 200 settled markets per candidate.

## Private data for the opening-sequence study

`scripts/capture_opening_windows.py` keeps one row per READY opening. It writes them to `~/dual-ai-alerts/private/opening_windows/` on the server; nothing goes to GitHub. Each row holds:
- every Coinbase BTC-USD trade received in (open − 180 s, open], with the immutable trade ID, exchange event time as received, and collector receipt time;
- trade-channel coverage events;
- missing-data flags.

Labels are added only after settlement, from official outcomes, when an export is produced with SHA-256 hashes.

How the fields map to Codex's contract:

| Codex field | Source |
| --- | --- |
| `event_id` | `trade_id` |
| `price` | `price` |
| `event_at` | `event_at_raw` |
| `received_at` | `received_ts` |
| `label` | `outcomes7` |
| `label_observed_at` | outcome row time |

Blockers, stated plainly:
1. Raw trades exist only since 2026-11-28 23:08Z.
2. ETH and SOL are not collected, so the cross-asset ablation cannot run.
3. Every market since then lies inside a protected evaluation inventory: FX1, IND1, CAND2, MK1, OF3 and now LOCK2/FX2. Codex's collision check would therefore correctly reject them.

Eligible non-reserved openings only exist once those studies close their inventories at their minimum counts. Until then Codex continues at fixture level, and no cross-model result is claimed.

## Safe integration handoff for Codex's branch

- Do not merge `codex/opening-sequence-research` wholesale. Its three useful commits are already on `fix/opening-selection-learning` (above).
- Future Codex work should branch from `fix/opening-selection-learning` at or after the commit that adds this document, and touch only `scripts/research_*`, `tests/test_research_*` and `docs/`.
- The scoring files it should treat as read-only are `scripts/shadow_lock*.py`, `scripts/*_status.py` and `research_artifacts/*/spec.json`. Registered specs are immutable.

## XM0: exploratory cross-asset check (retrospective, not a registered test)

Method: `scripts/research_xm0_candles.py`, using Coinbase public 1-minute candles. Only candles that closed at or before the open are used. A minute with no trades takes the previous close, if that close is at most 5 minutes old.
- Data: 610 settled markets, Nov 23–29. The first 60% were used to fit and the last 40% (244 markets) were evaluated once.
- Model: L2 logistic with C = 0.1.

| On the 244 evaluation markets | Brier | Calls at 0.55 | Accuracy | Coverage |
| --- | --- | --- | --- | --- |
| Base rate | 0.2532 | – | – | – |
| BTC-only returns, 1/5/15 min | 0.2521 | 32 | 59.4% | 13% |
| BTC + all six cross assets | 0.2657 | 142 | 46.5% | 58% |
| AI #1 as recorded | 0.2429 | 97 | 58.8% | 40% |

**Full cross-asset model vs BTC-only:** Brier difference CI [+0.003, +0.024], so it is significantly worse (it overfits).

**Single-asset additions** (Brier difference vs BTC-only, 95% CI):

| Asset added | CI |
| --- | --- |
| ETH | [−0.000, +0.007] |
| SOL | [−0.007, +0.000] |
| XRP | [−0.003, +0.003] |
| DOGE | [−0.002, +0.005] |
| BNB | [−0.002, +0.009] |
| PAXG | [−0.001, +0.002] |

None helps significantly. SOL is the only borderline lead.

This is retrospective, at 1-minute granularity, and the markets overlap other protected evaluations. It neither passes nor rejects anything. XM1 (second-level data, pre-registered) is the real test, and its freeze rule rejects XM automatically if development shows no gain over BTC-only.

## Integration of Codex `588e7b7` (codex/opening-evidence-validation)

All four commits were cherry-picked with `-x`:

| Codex | Here |
| --- | --- |
| `e52704b` | `7312523` |
| `ce991f7` | `e5b0d81` |
| `4a55849` | `8bf8f06` |
| `588e7b7` | `a14debf` |

`3c6121c` then fixes two problems those commits caused on the live Oracle data:

1. **Valid locks marked invalid.** The maximum AI #1 input receipt was bounded by `input_data_cutoff`, which is only the reference-price receipt. Other sources legitimately arrive after it and still before the open. The genuine 18:00 lock (+10.7 s, every input before the open) was being marked INVALID_TIMING. The bound is now the opening, which is AI #1's own `data_cutoff`.
2. **Kalshi benchmark empty.** The strict tier requires Kalshi's exchange event clock. `opening_quote_snapshots.quote_event_time` is NULL on every row (REST order book), so the strict tier's coverage is 0. A separately reported **receipt-timed** tier is added: receipt equals observation, which is no later than persistence, which is no later than AI #1's call, at most 5 s old. The strict tier is unchanged.

Two further adjustments:
- The capture's coverage check now includes the 2 s warmup.
- The FX2 amendment (`research_artifacts/fx2/amendment-20261129.json`) records the depth guard. It was made before any FX2 record could exist.

`proven_at_open` (published at or before the open) is structurally 0. Every candidate uses AI #1's opening record, and that record is generated 2.6–6 s after the open because the official target arrives late. LOCK2's registered class is the primary prospective measure: inference after the open, every input received before it, locked within 30 s.

Lock timing:
- `947ddf5`: the watch starts 60 s early, so the models are already loaded at the open.
- `62a4036`: the lock reads AI #1's frozen record from the journal instead of waiting for the alert-ledger row, which arrives at about +8–11 s.

Codex: base further work on `62a4036` or later.
