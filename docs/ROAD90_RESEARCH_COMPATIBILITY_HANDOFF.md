# ROAD TO 90 research compatibility

Independent review against the research integration commit `d23798c7cba4eda8e8a094625a87bdc7473a4d2d`.

Commit `cccfe8e` replaced the digest-bearing target-hit ledger API. The before/after table still had calls to its old reader and verifier, and the older sell-timing replay still called its removed fee helper. Use the restored pure fee helper only under the old research assumptions. Use the table only with the legacy digest-bearing target-hit format. It verifies records as read, requires an observed horizon, includes unresolved outcomes, matches entry price along with market, side, decision, target and horizon, and refuses ambiguous duplicate opportunities. The current UUID ledger keeps its existing format and API. This patch makes no ledger writes and performs no migration.

Eligibility tests place their cache and emergency-stop marker in an isolated temporary directory. The stale-lock test uses a controlled Windows process-list response, and a separate test confirms that an unavailable lookup leaves the lock intact. These tests do not verify an actual Windows scheduler or change its behavior. The Engine C stale-book check exercises the actual window builder using synthetic receipts and does not depend on a private bundle. All seven genuine checkpoint reference tests still require their evidence.

## Candidate branch review

- `codex/first6-price-research` at `d35340f` already has identical verified-order-flow exporter and test files on Claude's integration branch. Keep the integrated version.
- `codex/opening-sequence-research` at `7088631` already has its research implementation on the integration branch. The integrated version additionally protects LOCK2 and rejects reconstructed or late model benchmarks. Keep those stricter guards. The exporter, opening-sequence and lower-price research tests passed together on the pinned integration base with this package.
- `copilot/pr21-independent-verification` at `1e7b480` added 210/270-second horizons and a second 65¢ threshold to its older matched-exit runner, as well as WAL and retry changes to the separate paper-trading service. Use the new matched executable SELL module for the five registered 180–300-second horizons and 35–45¢ study. Review the older paper service in its own operational scope before considering its write-path changes. This patch does not alter that service.
- Content review of the remaining historical branches is open. There is no reason to import old production paths to recover these research features.

Apply this branch's single commit to the research integration branch. Apply draft PR #28 for the input-clock and onset research and the independent sell-timing commit from draft PR #27. Keep all work off Oracle. No genuine market performance was measured here.
