# Smart Scalp execution and scoring review

Reviewed Claude's integration through `db28980`, including the frozen SCALP2-P model, manual fill timestamp, and five-second paper-preview expiry. The frozen artifact and archived reports are unchanged. This branch is for review and testing.

## Research replay

`scripts/research_scalp2_entry.py` retains the registered CLI. Use a verified development-only export and a **new** output path.

```bash
python scripts/research_scalp2_entry.py \
  --paths /private/development.jsonl.gz \
  --selection research_artifacts/scalp1/selection_dev.json \
  --latencies 3,5,10,15 --out /private/new-execution-review.json
```

- Both passes use the absolute protected SCALP1 boundary. The historical observed quote clock, derived from journal time minus its recorded quote age, must be at or after simulated arrival. The first eligible taker ask needs enough displayed size. A resting quote that appears to be crossed is still a queue-free proxy and is excluded from the positive-net screen.
- The report counts simulated fills with unresolved outcomes separately. It gives net per resolved fill and withholds net per signal if any fill remains unresolved. The after-cost screen is descriptive. It does not qualify a strategy for live trading.
- Future model exports use the actual post-latency sell result and require the target net within the horizon. Training excludes unresolved cases. The revised exporter writes to a new file only. Do not run it against the frozen model path.

Claude's archived SCALP2-F run had no candidate. Within its historical definition of opportunities, ask-or-better simulated fill rates fell from 37% at three seconds to 19% at fifteen seconds. That is evidence of execution friction in the archived run. The corrected report needs a new export and independent prospective validation. No private book history or execution ledger was available here.

## Separate paper ledgers and measurement regimes

- The scoreboard separates theoretical spikes, simulated paper fills, and user-confirmed fills. The manual scoreboard uses modeled fees. Partial manual sells and verified broker fees remain outside this ledger contract.
- The dashboard retries a confirmation with the same UUID. The append-only ledger returns the original receipt even after a worker restart and rejects a changed payload with that UUID. Direct clients that omit the optional UUID retain single-request behavior.
- Missed observation windows no longer create definitive negative spike labels. During a feed outage the dashboard removes the old quotes and manual exit estimates. Manual thesis checks compare fair value with a size-qualified bid. The stored fill time survives restart.
- SCALP2-P accepts only the pinned frozen JSON. Restarts mark interrupted measurements unscored and preserve the recorded market grid. A target trigger requires a second fresh sell quote after latency. A price drop before execution can change a theoretical hit into a miss. Measurement gaps remain unscored.
- Corrected SCALP2-P labels are separated from the prior trigger labels. The old training base rate is omitted from the corrected scoreboard because its target definition differs. Before running a corrected prospective cohort, approve a new protocol, then freeze its expected label, comparator, artifact and market population. Do not pool old and new outcomes or treat the minimum sample count as validation.
- Each new measurement records missing model inputs. The worker currently has no live microstructure order-flow inputs or engine probability in its quote rows. Assess coverage per feature before claiming comparable offline and paper accuracy.

## Integration

Confirm a clean merge into the current Claude head and review the paper worker separately from 8768. The changes do not need a historical ledger migration. Leave the active paper worker and protected studies in place until the measurement protocol is reviewed. Keep existing archive hashes and model weights intact. No Oracle or Telegram change is made by this branch.

The read-only release verifier takes the expected full Smart Scalp and 8768 commit SHAs. It checks both releases, the frozen file digest and loaded-model digest, HTTP/API responses, paper-only state, and the absence of Telegram sends from the paper ledger. It no longer writes a fixed temporary file. Tailnet exposure still needs operator review of the reported Funnel configuration. The verifier was exercised only with local stubs.

Verification: 97 focused checks passed, including local release mismatch and outage fixtures. The broader offline run on `db0ae39` had 1,967 passes, six skips and eight live-test deselections with fixed-port deployment fixtures excluded. JavaScript and Bash syntax passed. The synthetic replay exercised all four human delays and model horizons. On 10,000 labelled fixture predictions, median aggregation was 206 ms versus 80 ms on the reference. Aggregation is scheduled once per minute. No Oracle CPU or latency was measured. Hosted CI and draft PR creation were blocked by GitHub API access in this environment.
