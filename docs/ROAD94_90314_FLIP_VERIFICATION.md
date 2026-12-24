# Command 90314 FLIP verification

## Evidence recovered

PRs #48–#51 remain the source for the V0 replay, four causal specialists,
recording-to-model pipeline, and sealed export. Their registered code and
pipeline are retained. PR #50 `799ba8c34894cedf85175bd9c8face41ec694d13` and
PR #51 `c88f711e4972f8b383177dd28b9208c6727fba48` passed hosted CI.

The published V0 74.33%, 83.55%, and 83.99% describe same-contract ask
fades following a visible spike. The rule uses a five-second jump in
one ask and weak movement in the other. The original ledger and source
tape remain unavailable, so the independent contribution of each
feature has not been isolated. The prior public study found four
comparable pairs from one market and two resolved pairs. Neither rule
observed the specified rise in the opposite bid in those two pairs.
These are previous diagnostics and provide no independent Kalshi
precision or profitability estimate. [V0 baseline](ROAD94_90282_OPERATION_FLIP.md)
[Matched controls](ROAD94_90284_FLIP_INTELLIGENCE.md)

The shared intake folder contained no new eligible recordings or
independently sealed packet. The four trained artifacts, genuine
advantage over V0 or price/momentum, actual notification lag and
profitability therefore remain unmeasured here. No proxy was reused
as a fresh independent assessment. The 94% target and promotion
criteria remain unchanged. Other prediction targets and Engines A–K
retain their existing research records.

## Published writer and isolated dynamic correction

The published SCALP2-P writer in `smart_scalp_service.py`, including the
copy at integration commit `665b202`, writes `TARGET_PREDICTION_OUTCOME`
from `tp_exit_step`. It iterates 30/60/120/240 seconds and builds a
separate deadline, arrival state, and result for each horizon. Its
target is the same fixed net threshold, 5 percentage points per
contract, at all horizons, and its stop is also shared. All four
results may legitimately agree when the event or stop occurs before
the first deadline. The existing writer regression produces a 30-second
miss and a 60-second hit when a quote jumps after the shorter deadline.
The published metrics join stores distinct horizon keys.

The reported 4,121 outcomes, 519 hits, and 3,602 misses were not
independently read from a ledger. This source review cannot bind them
to the deployed revision or establish whether a different writer
copied flags. PR #51 also reproduced the separate registered replay
slippage issue. An unchanged delayed ask was charged slippage
before checking the raw ask limit, collapsing both tested horizons
to `entry_repriced`. That older replay stays pinned for reproducibility.

The isolated `score_horizons` interface uses the existing PR #48
appreciation scorer with explicit immutable targets, horizon-specific
future paths, and a single market/side/decision identity. The scorer
compares a raw delayed ask with the decision limit, charges costs on
both fills, and evaluates the exit against the specific deadline.
It does not alter the live fixed-target model, its writer, or past
records. A synthetic path with fixed per-horizon targets produced
retained outcomes `False, True, False, True` at 30/60/120/240 seconds
with a five-second reaction and nonzero slippage. These are fixture
outcomes. A genuine assessment requires independently registered
candidate targets and outcomes.

Both sides use the same scoring code. The output separates price
bands through 70%, the final 30/60/120 seconds, and earlier stages.
Smaller economic targets and high-upside targets are separate cohorts.
The earlier entry cap stays in effect. All four manual scenarios and
eight usable-lead thresholds are represented. Failure accounting
separates missing or repriced entries, downside before target, missing
paths, target misses, losses after reaction, and late warnings.
Compare champion and challenger on identical decision keys using
`paired_failures`. Keep unresolved observations in the paired counts
and in conservative precision. `observed_lead` measures source data
age, inference, processing, delivery, and elapsed time to an observed
executable entry, and reports signed lead to onset. Missing clocks
produce no measured lead.

## Exact research worker handoff

Use the unchanged PR #51 exporter with the existing PR #46 quote and
official-evidence format. Run the PR #50 freeze and mature assessment
off-box with the output descriptor. Use a new verified cohort and
preserve the original 90301 window. The distinct 240-second target
comparison uses `research_road90_dynamic_flip.rows(market, 240)`,
which supports the raw path at that horizon. Do not fabricate a
240-second specialist artifact from a 300-second artifact. Run
PR #51's reference bid-touch audit before interpreting executable
results. [Export commands](ROAD94_90308_KALSHI_PACKET.md#exact-off-box-execution)
[Freeze and assess commands](ROAD94_90305_RECORDING_TO_MODEL.md#run-on-an-authorized-offline-worker)

For a verified market dictionary read by the existing PR #46 loader,
use the following interface. `locked` is the separately authenticated
mapping from horizon to exact target for that decision, and
`frozen_slippage` is the predeclared per-fill assumption.

```python
from research_road90_dynamic_flip import rows
from research_road94_dynamic_horizon import score_horizons

tape = market["rows"]
times = [quote["t"] for quote in tape]
cases = [
    (sample, tape, times)
    for horizon in sorted(locked)
    for sample in rows(market, horizon)
    if (sample.side, sample.t) == (locked_side, locked_decision_second)
]
result = score_horizons(cases, locked, frozen_slippage)
```

Report complete matched baselines with market and time-block uncertainty.
Reopen only subsequently eligible development windows for a new
challenger. Freeze each artifact and independent comparison separately.
Never replace a past score with a new policy result. Identifying the
deployed collapse requires an authorized sample with the exact writer
revision, original locked target and provenance, per-horizon outcomes,
and their quote path.

## Qualified notification boundary

`research_road94_flip_release` is an isolated formatter and admission
contract. It neither loads a Telegram credential nor sends anything.
The caller independently pins a reviewed `road94-flip-qualification/1`
attestation with assessment and registry digests, the exact model name
and digest, and the predetermined threshold and horizon. Its approval
interval must follow independently matured Kalshi evidence. Require
candidate assessment to account for temporal dependence, executable
depth, delays, fees, and slippage. The loader checks resolved and
unresolved denominators, a conservative precision lower bound, a
binomial sanity bound, and positive conservative net expectancy.
Approval and the attestation digest must come from outside the model
and sender. A synthetically generated attestation is only a test fixture.

The integration receives a `Warning` built from the immutable prediction,
the verified market record, and actual local clocks, and calls:

```python
from research_road94_flip_release import load_qualification, warning_preview

qualification = load_qualification(attestation_path, independently_pinned_sha, now)
decision = warning_preview(warning, qualification, now)
```

Use the returned warning identity to deduplicate in the existing
sender. Revalidate with fresh inputs before any retry and honor
`send_before`. Preserve the original lock and exact targets. A renderer
call does not prove real delivery or fill. The research assignment
provides no approved attestation and does not modify the alert services.

Focused local verification:

```sh
export PYTHONPATH="$PWD:$PWD/scripts"
python -m pytest -q tests/test_research_road94_flip_qualification.py \
  tests/test_research_road94_horizon_hit_audit.py
python -m pytest -q tests/test_smart_scalp_service.py -k scalp2p
```
