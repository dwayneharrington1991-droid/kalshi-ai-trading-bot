# ROAD TO 90 label register (command 90182)

Replacement specification for the unavailable 90151 wording. Approved by 90182 as the technical definitions; the
original objectives are preserved. Each label is an EXPERIMENTAL research definition, not the universal definition of a
reversal. Code: `scripts/research_road90_labels.py`. Tests: `tests/test_research_road90_labels.py` (8 pass).

Registered digest (SHA-256 of the canonical definitions, computed by `registered_digest()`):
`af5a61827f16b03118ae784dfc7bbd2648b4316743db92dac6e67b6abf63239f`

| Label | Definition | Status |
|---|---|---|
| L_ASK_RISE_2C | Executable ask rises by >= 0.02 within 15 s after t0 (existing Engine J label) | Approved experimental label |
| L_EXEC_REVERSAL | Executable bid falls by >= 0.02 below its t0 value within horizon H | Approved experimental label |
| L_SCALP_PROFIT | Some executable exit bid gives bid - entry ask - fee/100 > 0 within H; fee from the repository formula, not verified against the official schedule | Approved experimental label |
| L_SETTLE_REVERSAL | Official settlement contrary to the side favoured at t0 (YES if mid > 0.5); None when no official result | Approved experimental label |
| WARNING | Warning at tw with 5 <= t_onset - tw <= 120, where t_onset is the first L_ASK_RISE_2C time | Approved horizon rule |

Horizons: 5, 10, 15, 20, 30, 45, 60 and 120 s (10 and 15 s priority). Fractional-cent prices are kept as observed.

Status: definitions frozen and registered. NO evaluation has been run. Evaluation starts only when fresh eligible data
and the minimum sample requirements are met (no eligible recordings exist as of this register).
