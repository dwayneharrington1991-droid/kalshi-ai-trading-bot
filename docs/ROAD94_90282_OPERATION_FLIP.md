# Road to 94 Operation FLIP and Appendix A

## FLIP V0 recovery

The original detector is `scripts/research_road90_flip_research.py`
from commit `24d1fe513f433bad2dc97ae88154e4ca7c5db9ff`. It uses only the
two displayed executable asks. One ask has to rise at least one percentage
point in five seconds while the opposite ask rises by less than half a
percentage point. It abstains if the prior quote is unavailable. The later
`37dcd31` revision uses a ten-second per-side cooldown and a 30-second
processing guard. That guard does not establish live receipt freshness.
The ledger path is `~/.kalshi-research/prospective/flip_v0.jsonl` on the
owning worker. The historical ledger and source tape were absent here.

| Horizon | Published observed fades | Reproduced percentage | Published random-time fade rate |
|---|---:|---:|---:|
| 10 s | 1,184 / 1,593 | 74.33% | 55.1% |
| 15 s | 1,331 / 1,593 | 83.55% | 63.4% |
| 20 s | 1,338 / 1,593 | 83.99% | 69.1% |

These are arithmetic reproductions from the published 90204 counts.
The existing report describes 7,245 ledger records, 1,595 unique
candidate groups and roughly one market-hour. It scored a two-percentage-point
fall in the same quoted ask that triggered the detector. V0 had no
dynamic target and used no settlement label. The comparison with random
times measures conditioning on an already observed ask spike. It does
not isolate incremental value beyond a matched spike or spread control.
The historical results cannot establish opposite-side gains, accessible
bids, usable delay, or after-fee expectancy. The original protected or
viewed outcomes were not opened or rescored.
[Original scoring record](ROAD90_SCOREBOARD.md#flip-v0-diagnostic-rescoring-90204--not-flip-accuracy)

## Separate two-sided replay

The frozen V0 trigger was applied to both directly observed Polymarket
books at a one-second grid on two previously used four-hour development
contracts. The earlier two markets fit the 180-second dynamic peak model.
The final two previously assessed markets in the one-day archive were
excluded. This is a new cross-side development check on recorded quotes,
without an independent Kalshi result.

| V0 horizon | Same ask fade and opposite bid increase | Same ask fade only | Unresolved pair |
|---|---:|---:|---:|
| 10 s | 12 | 30 | 99 |
| 15 s | 13 | 34 | 157 |
| 20 s | 19 | 39 | 190 |

There were 472 V0 triggers across the two markets. For the opposite
side the outcome compares its future displayed bid with its own starting
ask. The two-point movement threshold is a diagnostic comparison with
V0's old label. The new dynamic target is fitted independently and has no
fixed gain. It admits any predicted price that clears an assumed two-point
round-trip cost before simulating entry and exit delays. It admitted
181 triggers at 180 seconds. At five seconds of manual reaction, one target
survived, 34 entries repriced, 105 outcomes were unresolved, and 41 resolved
without the retained target. Mean simulated net was −$0.0267 on 76 priced
attempts, including repriced entries. The estimate excludes unresolved P&L.
No tail observation is inferred from settlement or the other side.
[Cross-side and cost scenarios](results/road94_90282_v0_diagnostics.json)

## Pre-onset specialist research

The matched precursor experiment uses the same four development markets.
It matches by market, side, observed entry-price band, half-hour stage,
and spread. Controls require an observed path without a rebound or a
rebound already developing. Changes in displayed depth at unchanged
prices measure queue replenishment or depletion. They cannot separate
fills from cancels and do not establish traded absorption. The model
and quote/momentum baselines use pre-decision information exclusively.
The labels are used to construct retrospective matches, so this design
cannot estimate deployment precision or coverage.

There were 1,340 check rows with 162 fully observed 180-second paths.
For 10, 15 and 20 seconds of modeled usable lead, 11, 9 and 6 events
were eligible and only 1, 2 and 3 found matching controls. The single
market represented by those matches is too little for a held-out estimate.
Pooling fit events at 10–20 seconds left 22 distinct pairs, below the
25-pair support minimum. No specialist classifier was fit. The fitted
upper-quantile price target produced no substantial target among matched
cases. The full artifact reports every tested lead from 5 to 120 seconds
and bands from below 0.1% through above 70%. The very-low-price cells
had no usable matched evidence.
[Specialist matching and availability](results/road94_90282_matched_flip.json)

## Kalshi handoff and appreciation target

The new offline roster runner consumes a verified PR #46 phase descriptor,
the independently pinned pre-window price-target freeze, and an immutable
forecast sidecar. It records missing and incompatible engines for A–K
and MASTER, matched probability error at the registered reaction setting,
and conservative warning results across 5/10/15/20/30/45/60/120-second
usable lead requirements and 3/5/10/15-second reaction scenarios. The primary replay also reports
price bands, both sides, the final minute, the preceding minute and
earlier market stages. Use a horizon that fits before expiration.
Models must forecast the same event and the same dynamic price target.
No missing price is reconstructed by complementing an outcome side.

Register `road94_flip_roster` in the existing registry with:

- `protocol_sha256` from the command below.
- `target_protocol_sha256` from the matching PR #46 freeze.
- `horizon_s` from the frozen target roster.
- `models`, a mapping of registered Engine A–K or MASTER IDs to their
  immutable artifact SHA-256 values.
- `target` equal to `KXBTC15M_EXECUTABLE_PRE_ONSET_FLIP` for a strict
  large rebound, or `KXBTC15M_EXECUTABLE_PRE_ONSET_APPRECIATION` for the
  separately defined Appendix A target.
- `slippage_fraction_per_fill`, the preregistered adverse cost assumption.

The appreciation label imposes no fixed gain. It uses an independently
frozen target that clears fees and slippage. The onset threshold marks the
first small observed bid advance before the target. Entry must precede
that movement with sufficient usable lead, with a fresh recorded ask.
An adverse barrier measured from the entry bid competes with the forecast
target. Net return still charges the initial spread. The actual
displayed bid must still support the target after the exit reaction.
This target does not require prior drawdown or winning settlement.
Development simulation with public depth is outside the official
Kalshi measurement. No actual costs or alerts were generated.

The `road94-flip-roster/1` ledger manifest binds the registry, prospective
phase, exact target and horizon, target-freeze SHA-256, five-second primary
reaction, ten-second primary usable lead, row count and JSONL digest.
Each `predictions.jsonl` record has `engine`, `ticker`, `side`,
`model_sha256`, `probability` (nullable), `target_price`, `input_cutoff`,
`emitted_at`, `available_at` and `decision_at`. All clocks use UTC epoch
seconds. The original quote tape, both-side depth and official fees
are required through PR #41. Preserve protected windows and do not infer
clocks or substitute the public archive. No eligible private packet was
present here, so actual engine contributions and useful Kalshi lead
remain unmeasured.

```bash
export PYTHONPATH="$PWD:$PWD/scripts"
export SLEDGEHAMMER_OFFBOX_WORKER=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -c 'from research_road94_flip_roster import protocol_sha256; print(protocol_sha256())'
python -m research_road94_flip_roster --config "$CONFIG" --config-sha256 "$CONFIG_SHA" \
  --freeze "$TARGET_FREEZE" --freeze-sha256 "$TARGET_FREEZE_SHA" \
  --ledger "$LEDGER_DIR" --ledger-sha256 "$LEDGER_MANIFEST_SHA" --out "$NEW_REPORT"
```

For public reproducibility, supply the pinned TickFoundry book archive
and reference metadata from PR #45. Use new output paths.

```bash
python -m research_road94_flip_specialist --packet "$BOOK_DIR" --out "$NEW_MATCH_REPORT"
python -m research_road94_flip_v0_audit --packet "$BOOK_DIR" --out "$NEW_V0_REPORT"
```

A three-line formatter exists only for explicitly marked research previews.
It requires a valid side, independently supplied target, estimated onset
and time to target, and displays fractional percentage quotes. It has no
notification or order path. Actual Telegram timing needs a separately
authorized send-and-receipt measurement on a qualified release. Claude's
operational responsibilities, collectors, automatic learning, and prior
prediction categories remain under their existing protocols.

[Prior verified packet requirements](ROAD94_90277_SELECTIVE_OPPORTUNITIES.md)
