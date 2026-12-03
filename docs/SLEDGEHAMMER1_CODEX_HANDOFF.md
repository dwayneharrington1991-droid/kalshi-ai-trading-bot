# Sledgehammer independent execution audit

## Checkpoint

- Claude coordination base is `29366bdc818e45a9e196dbaf7f2b037c6165919d`.
- Published Copilot checkpoint reviewed is `6307c5016b149cb29dc460d99b42084dbd827354`. Its contract-price models and adaptive-exit work are already on Claude's branch.
- Codex branch is `codex/sledgehammer-scalp-economics`. Implementation is `edb480791291e2d2f5259732f969da91ab69052c`.
- Earlier PR #7 is merged. GitHub reports green CI on its head `57f0225bcf51992be7d52ddaa1e869d01694bcfc`. That result is independent of this research branch.

## Corrections to the comparison

The published target-table report covers 60 overlapping signals in 11 markets. It reports 70% target touches and +1.76¢ net per signal, with a market-clustered interval of −16.17¢ to +14.36¢. Its target selection uses the eventual entry fill, and its target exit uses the price touch without exit reaction delay. The published overlap-limited case records 15 signals, 40% target hits and −12.60¢ per signal (95% market-clustered interval −23.43¢ to −0.60¢). Its code limits positions per side, which still permits opposing positions in a market, and estimates exit eligibility from the touch or planned deadline. Those figures establish a reason to treat the original headline cautiously. Multiplicity, decision-time pricing, and execution delay can all affect the measured result.

The supplied 101-trade aggregate implies about −7.07¢ net per simulated trade. A 61% profitable fraction can coexist with net losses when the losing tail and fees outweigh the winning trades. This aggregate contains too little information to attribute the losses to entry selection, late exits, or fees. The individual records were unavailable here. Neither report supplies evidence for a live profitable policy.

## Research implementation

Run from the repository root with an approved development gzip export in the existing `research_scalp` market-path format:

```bash
python scripts/research_scalp_execution_audit.py --kalshi /path/to/development-export.jsonl.gz
```

The read-only CLI uses the pinned Engine E target model and restricts the cohort to whole markets in the already explored development block ending at the earliest XEX protected boundary. It chooses the target from the observed ask and remaining time at the decision, reserves the simulated position across both sides starting at the entry signal, and holds that reservation until a simulated executable exit or contract close. It compares a timed exit, the frozen target, a fixed after-fee stop, and a causal 15-second bid reversal rule at 3, 5, 10 and 15 seconds of reaction delay on both legs. All rules are reported. The runner makes no data-dependent policy selection.

Results include two separate comparisons. The sequential portfolio replay lets each policy change later re-entry eligibility. The matched-entry analysis holds the baseline entries fixed to identify the effect of exits alone. Both report uncertainty at the market level. Missing exits remain unresolved with payoff bounds, and a bid touch counts as an executed target only if an executable bid still meets it after reaction delay. Metrics include gross P&L, fees, win/loss size, delay, target misses, entry-price and market-phase groups, adverse and favorable movement, and drawdown under the full-loss bound.

Execution uses one contract and displayed top-of-book size. It models fill uncertainty through receipt, latency, size and price-limit checks. Queue priority, larger fills, exchange-side execution, genuine settlement P&L and cross-exchange pressure are outside this replay. The fixed stop and reversal rules are hypotheses. The earlier development block can diagnose behavior and compare candidates, with a separate untouched prospective study required for promotion.

## Verification and next inputs

- 154 local tests passed across the new audit, contract-price research, the target model, the scalp service and sender, the master recorder, prospective protection, and dashboard handling. Bytecode compilation and `git diff --check` passed.
- Synthetic regressions cover same-side exits, target immutability despite order-arrival price improvement, opposing-position suppression, delayed target misses, depth checks, reversal/stop/time decisions, missing outcome bounds, matched attribution and protected-window refusal.
- No raw authorized development market-path export or 101-trade ledger was present in the workspace. No new accuracy or profitability estimate is available.
- Claude can run the CLI on the eligible export and compare the paired exit differences and winning versus losing payoff sizes before changing Engine E. Integrate the runner and tests as offline research tooling. Keep the protected prospective windows, live target artifact, FIRST 6 MIN, FINAL 5 MIN, Telegram policy, production thresholds and services outside the change.
