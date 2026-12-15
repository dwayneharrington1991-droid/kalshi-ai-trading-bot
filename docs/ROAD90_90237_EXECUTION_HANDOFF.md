# ROAD TO 90 tournament execution handoff

Command 90237 checked the selected Codex Cloud workspace, the shared transfer directory, the published repository refs and the latest visible Claude integration. The checksummed [worker inventory](../research_artifacts/inventory/road90-90237-cloud.json) records what was actually available. The matching independent collector worker was unavailable through this environment. Its archive, process and scheduler status were not queried.

## Admission result

| Source | Verified evidence | Tournament disposition |
| --- | --- | --- |
| Local December 1–2 export | One unique bundle with two checksum-identical copies. The user-pinned manifest covers 107 markets and declares 62,801 Kalshi quote observations, 170,895 book rows and 499,795 cross-market rows. Both manifests and all six compressed-file copies matched. | Excluded. The existing protected-cohort guard rejects the interval. It was previously examined and lacks manifest-level quote receipt provenance. Compressed bytes were hashed without decoding outcomes. |
| October 1–7, 8–14 and 15–16 BTC | Published repository evidence describes historical Binance spot trades and completed venue-only tests. No matching raw archives or receipts were local. | Already used by other studies. Keep as published context and exclude from fresh validation. They do not supply Kalshi entry, exit or outcome records. |
| October 17–23 BTC | Claude integration commit `13324c8b6453bc8ffc2c4ef0c1944a22658dc58b` reports the 90234 study running and a Coinbase collector restart. This is the latest published note observed. | Leave reserved to 90234. No newer run evidence or local archive was available. |
| Independent receipt-clock Kalshi or synchronized BTC/Kalshi cohorts | No matching packet in the workspace or shared transfer directory. | No admitted markets. No historical configurations executed and no leaderboard. |

The inventory includes every source checked by the current shared coordination guard, with verified source SHA-256 pins and original named windows. It separately lists the cohort and SCALP1 reader exclusions, the known reuse of October venue windows and the December 17 boundary for the existing receipt-clock studies. It is an observation of this worker. It is not a new eligibility registry and does not override a registered window. The owning worker must provide any newer exclusions, its actual candidate spans and independently issued digest receipts.

The older bounded large-movement runner, `scripts/research_road90_breakthrough.py`, is already in the repository. Its preregistered scope differs from command 90236. Published refs and open PRs had no identifiable 90236 tournament runner at this checkpoint. PR #35 has green hosted tests and a green secret scan.

## Inputs for the execution worker

Provide the reviewed 90236 source SHA and independently pinned eligibility registry before running any candidates. Keep raw captures and labeled outputs on the authorized private worker. Share only sanitized run measurements and manifest digests through the repository.

| Tournament target | Required packet evidence |
| --- | --- |
| Venue-only BTC | Original archive and publisher digest per day, exact UTC coverage, venue/product and timestamp units, and actual receipt timestamps when learning real-time availability. List the columns and observed gaps by phase. |
| FLIP WARNING and executable dynamic targets | Both Kalshi sides with executable bid/ask and displayed sizes, stable market identifiers and open/close, event/receipt/snapshot clocks, gap/reconnect evidence, strike/rule/fee identity, and any eligible matching BTC feature receipts. Usable warning estimates need delivered timestamps or an explicitly identified latency simulation. |
| BUY, SELL, and after-fee policies | Qualified entry/exit quote paths, effective fee rule, depth, side and price, delay scenarios, adverse and unresolved exits. Carry unobserved and missed executions into the accounting. |
| Opening, FIRST 6 MIN, MINUTE-6 FINAL, FINAL 5 MIN, MASTER | Original immutable prediction records and exact targets, model and configuration identities, feature receipt clocks, cutoff, source-proven reference or official outcome, and maturity timestamp. Keep BTC price targets and 15-minute contract settlement distinct. |

For a new standard `sledgehammer-cohort.v1` registry, verify the separately supplied registry digest and test it against the existing guards before opening candidate packets. The reviewed runner must enforce its own target-specific rules as well.

```bash
export PYTHONPATH="$PWD:$PWD/scripts"
export SLEDGEHAMMER_OFFBOX_WORKER=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1

python - "$REGISTRY" "$REGISTRY_SHA" <<'PY'
from pathlib import Path
import sys
from research_engine_c_streamed import preflight
from research_master_coordination import guard_cohort
from research_sledgehammer_cohort import registry

preflight()
plan = registry(Path(sys.argv[1]), sys.argv[2])
guard_cohort(plan)
print("Registry and current shared exclusions verified")
PY
```

Use the published runner's own CLI when its source is available. Start with one small registered batch, one worker and one CPU thread per library. Use a cache identity covering the feed/clock/market cohort, raw digests, features, source revision and target. Cache the pre-decision features separately from labels and use fit-period-only transformations. Bind the checkpoint to those identities, protocol, exact variant IDs and phase. A restart must verify the checkpoint before reusing it. Write raw results privately and publish counts of completed, skipped, failed and duplicate configurations. Keep the final holdout outside development leaderboard selection. A full catalogue does not count as a full execution.

For each leaderboard row, retain chronological split ID, target and horizon, independent market count, unresolved and abstained counts, coverage, baseline, signed effect and uncertainty. Retain after-fee accounting and execution failures for trade policies. A ranked historical winner has no release authorization.

This handoff leaves the existing collectors, shadow predictions and production settings untouched. No tournament results were fabricated.
