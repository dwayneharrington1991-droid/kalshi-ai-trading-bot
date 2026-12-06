# Sledgehammer expanded takeover handoff

This branch integrates Claude's `46150a5` and reviews Copilot's `08a0324`. The latter is a documentation checkpoint. The collector, quote snapshot, and raw-trade exporter landed on Claude's branch. Previous Codex SHA `6696435` passed exact-SHA hosted CI. No access to Oracle, private fresh data or protected outcomes was used for this review.

## One proposed adoption

r1 could not freeze. r2 fixes the schedule but its three executable-bid/exit protocol fingerprints still fail on the integrated source. The older Codex four-hour proposal is withdrawn in favor of r2's six-hour schedule. r3 preserves r2's windows and protected inventory, records r2's original checksum, and pins the current fingerprints plus recursive local source hashes, the target-table artifact and the explicit 20¢/65¢/70¢ entry policy. Git retains all three originals/proposals. Claude independently confirmed the mismatches originated in a Windows CRLF checkout. The proposal uses Claude's LF-canonical verifier and adds target-table byte verification and explicit policy checks. Run it on the exact adopted source before export, freeze and evaluation:

```bash
plan=research_artifacts/cohorts/sledgehammer-cohort-20261208-r3.json
read -r plan_sha _ < "$plan.sha256"
python scripts/registry_fingerprints.py verify --registry "$plan" --registry-sha256 "$plan_sha"
```

Claude should adopt exactly one manifest before fit data exist. This PR does not declare an operational study change. MASTER v1 has a candidate freeze fingerprint in the audit manifest and still needs a separate `master_v1` input/head/version declaration and independently verified labels. No automatically added heads or model promotion.

## Collector, snapshots and transport

Review of `2d1d488` and `b00f079` confirms bounded top-depth selection and inclusion of the imported library in staging, backup and rollback. Exact depth parity ran locally. Live CPU, throttling and the 140-second sample remain Claude's production observations. The reported 99.86% trade recovery cannot be independently reproduced without the raw hour. It also cannot establish missing displayed depth.

The flow exporter now reads trade, coverage and heartbeat tables at one SQLite read epoch. A stale heartbeat or session after reconnect cannot give positive coverage evidence for the prior session. Malformed, missing or future exchange event times invalidate their receipt second and break CVD continuity. Genuine observed zero remains possible only inside positively covered windows. The deduplication key in storage is venue plus trade ID. Kraken's v2 trade side is passed through as aggressor, and Coinbase market-trade maker side is inverted. Both price and size are passed as USD and base BTC values by the current collector; verify those semantics against the actual exported records and upstream documentation before reuse. No audit here proves live sequence completeness. Private transfer still needs exact cohort quote and level snapshots, recovery boundaries and checksums. The quote snapshot refuses source scans without a range index and handles malformed candidate feature containers while retaining the valid projection.

## Durable BIDSHADOW-2 proposal

Use a separate future registration and distinct output path after Claude confirms all other frozen windows and an artifact digest. Freeze the code, price-artifact identity and primary baseline before opening any outcomes. Specify 120-second bid and five-second reaction, quote limit and size, market coverage and no-alert research mode. Keep unresolved entries and exits in the report. Report restart windows and quote freshness separately. Do not promote using the earlier interrupted BIDSHADOW-1 result or use its ledger for BIDSHADOW-2.

The v2 recorder rejects stale and future quotes on both entry and exit, uses the actual decision lock before reaction, preserves price-above-limit evidence across restart, and separates that miss from absent executable asks. It has indexed pending restoration and a 64 MiB SQLite page budget. Prior prototype ledgers receive additive fields only after artifact identification. Ledger I/O failures raise; there is no service hook or activation. A final prospective date, signed/coordinated protocol adoption, and observer soak still require Claude.

## MASTER v1 off-box

`research_master_v1_frozen.py freeze --help` and `evaluate --help` expose the fit/calibration/future split. The fitter builds portable price-only, stack and price-interaction models. Binary candidates get a logistic calibration map from the separate calibration partition. Numerical candidates preserve separate bid, expected net, and conditional time units. The original development CLI retains leave-one-engine-out comparisons. The future evaluator uses exact manifests, refuses to open outcomes before maturity, verifies frozen artifact provenance and reports matched paired Brier/MAE with whole-market bootstrap intervals. The loader separates official settlement, BTC opening-to-minute-six and BTC minute-six-to-close labels. Conditional time to target is conditional on an independently verified hit; report it alongside target hit and missing-outcome coverage, not as time to sell for every signal.

This implementation does not derive path labels, estimate uncensored hazards or produce trade advice. Source owners must freeze delay, fee, entry, target and stop semantics in the label export; no future snapshots can enter the model features. Regression tests cover artifact serialization parity and prospective file access gates. There is no genuine fresh training cohort yet, so no new artifact, profitability claim or 85% result.

## 8768 verification boundary

Recheck market-history output parity against the local fixtures before any release review. The reported 48% to 60% Oracle rollback cannot be attributed to a particular hot path without same-build CPU profiles and workload, poll, contention and journal statistics. Keep Copilot's tested bounded aggregation and do not retune model `b50b9dc30f6d664c`, threshold 0.55, port 8768, or Telegram behavior. Only Claude has deployment authority.
