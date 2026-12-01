# Smart Scalp next 2–5 minutes

The upstream status checkpoint `9553506` reports `cdb47ee` installed on 8770 and `363a4af` on 8768. It reports legacy PAPER scalp delivery active, SCALP3-PT collecting silently, and the read-only account monitor NOT_CONFIGURED. These are repository reports. This environment has no authorized Oracle SSH identity and cannot verify current service state.

## What the release measures

Smart Scalp uses the executable best bid of each side in the same Kalshi contract. Direction means the change in that bid at 120/180/240/300 seconds, including a separate FLAT outcome. A one-contract displayed bid is required and the first receipt at or after the horizon must arrive within four seconds and strictly before close. There is no settlement-price substitution. The fixed 30-second observation grid is separate from the frequently refreshed dashboard. Both sides are frozen using past observations only. Observations and decisions are inserted into a new `scalp/horizons.sqlite3`; existing books, forecast journals and account data are preserved.

The paper execution diagnostic uses one displayed contract, entry at the first observed ask at or below the original ask after assumed Telegram plus human delay, and actual fee rounding for both legs. A +3¢ net take-profit or −10¢ net stop triggers an attempted exit after human delay. At a preplanned horizon deadline the first size-qualified bid within the observation tolerance can execute the time exit. The simulator does not assume access to queue priority, unobserved depth, intrapoll price touches or extra size. Unobserved entry and exit are reported separately. Missing exits suppress complete P&L averages. Overlapping research signals are independent scenarios, not a capital-constrained portfolio. The existing authenticated fill tracker separately handles actual partial fills and weighted positions.

The top card shows the frozen shadow direction for each side and horizon alongside the actionable WAIT decision. It refreshes current bids and asks independently, shows the lock time and expiries in UTC, and hides expired or stale directions. The 24-hour scoreboard separates correct, wrong, WAIT, FLAT and unverifiable rows. An unchanged bid never counts as a correct directional call. The offline evaluator studies market base rates, Kalshi book features, book plus momentum/depth, and a matched Coinbase momentum candidate. The no-change bid error and a deterministic non-AI paper control provide separate benchmarks. It reports fixed confidence thresholds, accuracy, coverage, Brier score, calibration bins, bid MAE, and execution at 3/5/10/15 human seconds. The Wilson intervals are descriptive and unclustered. Grouped uncertainty and a separate forward release decision are required for a promotion claim. Kraken, executed pressure, CVD, multi-level fills and actual Telegram delivery timing require additional timestamped evidence; the release does not substitute proxies for these.

The original 8768 models, five-line dashboard and Telegram cadence are outside this change. Scalp's existing PAPER, actual-fill and FINAL 5 MIN notices retain their own outbox/policies. The legacy Smart Scalp sender can send one clearly labeled RESEARCH / UNVALIDATED forecast per market, once a fresh locked snapshot has a directional prediction. It uses the existing outbox, respects the master switch and explicit kind allowlists, waits for adequate liquidity and has the lowest alert priority and a short delivery deadline. If the current `telegram.json` explicitly lists kinds, it must include `RESEARCH_FORECAST` for delivery. The existing opening and minute-six quiet windows remain enforced even when custom quiet windows are configured. The minute-10 settlement forecast continues independently.

## Reproducible evaluation

Freeze and record the cutoffs before evaluation. Use only this version's newly captured quote journal, with separate complete market windows for development, validation and prospective comparison. Use assumed delivery time explicitly until actual delivery observations exist.

```bash
python scripts/research_scalp_horizons.py --ledger horizons.sqlite3 \
  --development-start <utc-epoch> --validation-start <utc-epoch> \
  --prospective-start <utc-epoch> --end <utc-epoch> --delivery-seconds <seconds>
```

The CLI fits from development only and opens SQLite in read-only mode. Select any follow-up method using development/validation only, then freeze its identity and criteria before consuming a separate forward block. No actual four-horizon prospective cohort was available in this environment. The upstream SCALP3-TPX fresh 57-market/334-signal replay reports PT3 −2.1¢ net per signal at 5 seconds, 95% clustered interval −3.3¢ to −0.9¢. This is separate from the registered SCALP3-PT 300-market study and from fixed-horizon bid direction.

## Guarded existing installation

After verifying green hosted CI on the exact commit, run from an authenticated Oracle owner session as `opc`. Confirm an authorized maintenance window without a concurrent release, reconfirm the baseline 8770 install and health, and use the repository's Tailscale-only setup. This upgrade stages selected files from the pinned SHA on the isolated branch before switching code. It requires prior ancestry, active services, legacy Telegram delivery mode, available memory/disk, and a healthy 8768 build with a verifiable identity. It preserves systemd unit definitions, all settings and journals. Installation restarts the three existing 8770 scalp units. It verifies timely PAPER state, the build SHA and a current horizon probe, and compares the 8768 build identity. Failure or normal termination restores the old code and verifies PAPER readiness. Run in a persistent owner terminal so an SSH disconnect cannot interrupt the change. As with other shell installers, a host crash or SIGKILL can interrupt automatic rollback.

```bash
repo=/home/opc/kalshi-ai-trading-bot
sha=<verified-full-sha>
branch=codex/smart-scalp-horizon-forecast
git -C "$repo" fetch --no-tags origin "refs/heads/$branch:refs/remotes/origin/$branch" &&
git -C "$repo" merge-base --is-ancestor "$sha" "refs/remotes/origin/$branch" &&
stage=$(mktemp /tmp/kalshi-scalp-upgrade.XXXXXXXX) &&
git -C "$repo" show "$sha:deploy/oracle/upgrade_smart_scalp_horizons.sh" > "$stage" &&
bash -n "$stage" && bash "$stage" "$sha"
```

Confirm both existing routes, check 8770's `/scalp/api/status`, confirm Telegram mode and account state are unchanged, and follow the smoke test across a full market and the next rollover. Verify that the horizon scoreboard records closed-market samples and that the outbox records at most one timely RESEARCH_FORECAST per market, including its Telegram acknowledgement and delivery latency. A queued, suppressed or expired notice is not delivery evidence. Record the reported backup directory. If recovering from a host interruption, inspect the exact marker and backup directory under the same deployment lock before restoring the prior code and restarting only the three scalp units. Do not reconfigure the read-only key as part of this release.

## Prospective release gate

For a future promotion review, preregister one model artifact, one decision policy and signature, allowable inputs, first eligible forward market, and explicit market/horizon selection and latency assumptions before evaluating. The proposed minimum is at least 300 independent forward markets and directional calls in at least 100 distinct markets per advertised horizon, with at least 10% directional coverage among all eligible side opportunities. Count missing/invalid outcomes explicitly. Require measured directional accuracy, confidence calibration on adequately populated bins, and improvement over matched Kalshi-only baselines with market-clustered uncertainty reported. Require positive market-clustered lower confidence bounds for after-fee net per signal at the measured delivery latency plus the preregistered human delay. Report sensitivity at 3/5/10/15 seconds, risk and drawdown, and performance by predefined regime. This is a review protocol. The release has no path that automatically promotes a candidate based on a metric or a supplied file.
