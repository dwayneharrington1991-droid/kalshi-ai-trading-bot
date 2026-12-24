# Command 90316 FLIP predictive research

## Price and cost audit

The existing quote reader admits prices from 0.01% through 99.99% and
requires displayed size for at least one contract. A 0.1% entry is
eligible at the quote layer when the raw book supports it. The 70%
research BUY cap remains in the economic label and the existing
qualification policy. The older high-upside filter and the broader
after-fee appreciation label are separate. The late specialist still
fits asks of 10% or less inside the last 120 seconds.

A low ask is not a low break-even target after rounded fees. As a
cost illustration for one contract, at a 0.1% ask, fee multiplier 1,
and 0.5 percentage points of slippage on each fill, a displayed
3.1% exit breaks even and 3.2% leaves a positive net. Those values
are scenarios, not candidate targets or measured profitability.
Use the official schedule effective for the recorded market and the
sealed per-phase evidence.

I inventoried the four previously examined public TickFoundry
Polymarket development books using the existing pinned archive and
receipt-clock grid. I excluded the other two archived markets.
Each counted second had a positive uncrossed bid and ask with at
least one contract displayed on both sides. The minimum displayed
ask in the development archive was 0.2%. There were **zero**
seconds at or below 0.1%. The band above 0.1% through 1% contained
**506 UP** and **939 DOWN** side-seconds. Adjacent seconds can reuse
a fresh quote. These are availability observations in four-hour
markets and give no independent Kalshi accuracy or executable fill
evidence. [Pinned public archive and baseline](ROAD94_90282_OPERATION_FLIP.md)

## Existing replay improvements

The four specialists remain intact. The historical trainer adds a
diagnostic ablation of the learned two-book model. It removes only
the original V0-style threshold indicator and retains the continuous
ask differences, spreads and momentum in the same feature prefix.
It uses the same fit and calibration rows and compares with both the
full two-book model and quote/momentum on the same prospective rows.
This tests the incremental value of the threshold conditional on the
other features. The previous 74.33%, 83.55%, and 83.99% were same-ask
fades after a spike. Their original ledger remains unavailable.

The existing assessor now reports **0.80, 0.85, 0.90 and 0.94 score
cutoffs** at each 10/15/20-second usable-lead requirement and each
3/5/10/15-second reaction scenario. Those are policy cutoffs.
The actual achieved precision and the four precision-level diagnostics
are separate fields. The primary five-second reaction scenario also
reports price bands. The first warning per market is selected for
each policy, and unresolved warnings remain in conservative precision.
A fixed-seed UTC-day block interval is descriptive. The precision-level
diagnostics require at least 100 warning markets and five warning
days, and both the comparison-adjusted lower bound and the day-block
lower bound must clear the requested level. The diagnostic is separate
from executable after-fee qualification and does not authorize release.
The probabilities stay calibrated to the original 10-second lead and
five-second reaction label. Other timing settings are stress scenarios.

The checkpoint retains the entry ask even when specialist features
are unavailable. Such rows stay in the eligible coverage denominator
and retain their price band. Reported band coverage starts after the
existing economic screen. Target price, conditional time to target,
downside and fee-aware labels use the existing PR #50 paths. No delivery
component, alternate exporter or alternate scorer is introduced.

## Claude execution inputs

The approved shared folder contained no new eligible Kalshi packets.
Provide the PR #51 exporter with a finalized set of sequenced
research recordings carrying explicit exchange event and local receipt
timestamps, independently pinned file indexes, exact official 15-minute
market rules and settlement records, and effective fees and digests.
Both contract sides need genuine displayed quote sizes. Include
sufficient untouched markets near 0.1% to estimate performance on
the band and enough receipt coverage to separate 10/15/20-second
warnings from missing paths. Retain true delivery and executable
entry clocks separately if assessing observed usable lead.

Use a fresh registered fit, calibration and prospective window. Keep
all prior windows and fingerprints pinned. For this historical replay
revision, add `"score_cutoffs": [0.8, 0.85, 0.9, 0.94]` to
`road94_flip_history`, generate its new protocol fingerprint, and
use a new checkpoint directory. Run the existing freeze and assessment
commands unchanged. Do not refit to these prospective results.
A new challenger can use later separately eligible development windows.
[Packet export](ROAD94_90308_KALSHI_PACKET.md#exact-off-box-execution)
[Fit and assessment](ROAD94_90305_RECORDING_TO_MODEL.md#run-on-an-authorized-offline-worker)
