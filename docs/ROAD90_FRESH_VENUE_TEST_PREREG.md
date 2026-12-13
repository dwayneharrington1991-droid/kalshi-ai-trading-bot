# Fresh untouched test of the 5 s and 10 s venue candidate — PRE-REGISTRATION (command 90228)

Committed BEFORE any fresh outcome is computed. Bitcoin price only; not Kalshi accuracy.

## Candidate (frozen from the 90225 run; no change)
- Logistic regression on the 11 causal features (research_road90_venue_pred), standardized with development statistics.
- Horizons: 5 s and 10 s ONLY (chosen from the 90225 result; the fresh test covers only these two).
- Fit ONLY on 8–12 Oct 2026. The fit is deterministic and reproduces the 90225 model.

## Fresh untouched data
- 15 Oct 2026 (admitted; its outcomes were never used) and 16 Oct 2026 (to be downloaded and checksum-verified before use).
- Both days lie before the earliest protected window (24 Nov 2026 09:45 UTC). Not validation data from 90225.

## Test (single, fixed)
- Baseline: sign of the 15 s return. Candidate: the frozen logistic model.
- Directional accuracy difference per horizon, block bootstrap 60 s, 1,000 resamples, seed 225.
- Multiple comparisons: Bonferroni over the 2 horizons (alpha 0.05).
- Claim rule: "adds value" at H only if the corrected lower bound of the accuracy difference is above 0.

## Not allowed
- No re-fitting, no horizon or feature changes, no threshold changes after seeing the fresh results.
- Any failure is recorded as a failure. The 90225 result is not replaced.
