# Last two minutes flip study

The research target is whether the side trailing at 120, 90, 60, 30 or 15 seconds before contract close subsequently wins the official Kalshi settlement. The leader is the side indicated by the latest eligible instantaneous CF Benchmarks BRTI observation and the contract strike. Official settlement uses Kalshi’s published final-minute reference calculation and the market’s exact strike rule. A temporary opposite-side reference reading is a separate target with its own denominator. Results at one checkpoint never replace another checkpoint.

## Private exports

Use read-only copies or exports. Register an independent development interval and later assessment interval before the assessment starts. Export the complete settled market census for the declared intervals, including markets with no capture, and the complete protected cohort inventories. Grid slots without official outcomes and markets without usable captures are counted separately. Exports built after the fact from candle end times, market outcomes, or present-day quotes cannot provide original checkpoint evidence.

Claude's separate FLIP1 prospectively evaluates a Coinbase/Kraken settlement-reference proxy. This study keeps its inventory protected and requires independent cohort data. Its official-reference results and any proxy-only results have different target definitions from FLIP1 and must be reported separately. FRONTIER1-P, SCALP1 and SCALP2 are also protected.

| Input | Required evidence |
| --- | --- |
| Study spec JSON | `schema` equal to `last-two-minute-flip-v1`, `registered_at`, `develop_from`, `test_from`, `test_until`, one `reference_source`, fixed `slippage_usd`, and `protected` mapping each registered cohort to its complete list of `ticker` and `opens_at` records. |
| Official JSONL | One record per contract with `ticker`, `opens_at`, `closes_at`, `observed_at`, `outcome`, `strike_type` of `greater` or `greater_or_equal`, `settlement_source` of `CF_BENCHMARKS_BRTI`, `averaging_window_seconds` of 60, `threshold`, and the authentic market rule archive's SHA-256 as `rule_fingerprint`. An optional `brti_reference_path` contains original `price`, `event_at` and `received_at` per second. Crossing labels require complete coverage. |
| Capture JSONL | One original immutable record per `ticker` and `seconds_remaining`, with `opens_at`, `closes_at`, exact `decision_at`, `recorded_at`, `reference_source`, `reference_price`, `reference_event_at`, `reference_received_at`, `threshold`, `threshold_received_at`, matching `rule_fingerprint`, `sigma_per_sqrt_second`, `volatility_window_started_at`, `volatility_window_ended_at`, and `volatility_received_at`. |
| Optional quote and flow | Quote fields are `side`, `bid`, `ask`, `ask_size`, `taker_fee_usd`, `received_at`, `recorded_at` and optional exchange `event_at`. Capture optional `recorded_live_p_up` with `recorded_live_at`. The verified Coinbase and Kraken `trade_captures` and `books` formats are exercised in `tests/test_research_last_two_minute_flip.py`. |

Use offset-aware timestamps and the original receipt clocks. Reference events, receipts and the completed volatility window must be within five seconds before the checkpoint. The frozen record may take up to one second to persist. All feature inputs must already be received by the checkpoint. Depth requires a verified 20-level book at both venues within two seconds and complete, timestamped execution coverage over the preceding minute. Other reference sources produce `PROXY_ONLY` evidence. Require an authorized BRTI source to prepare customer-visible directional probability estimates.

Hash each private original externally and compare its hash with the authenticated export manifest before running. The evaluator verifies file bytes and matches archived rule identity across inputs. It relies on the custodian to verify the author, archived rules, cohort inventories and claimed source clocks. Store inputs and reports outside the repository.

```bash
PYTHONPATH=. python scripts/research_last_two_minute_flip.py \
  --capture /private/checkpoints.jsonl --capture-sha256 "$CAPTURE_SHA" \
  --official /private/settlements.jsonl --official-sha256 "$OFFICIAL_SHA" \
  --spec /private/flip-study.json --spec-sha256 "$SPEC_SHA" \
  --out /private/new-flip-report.json
```

The runner only creates a new output file. It returns 2 for an insufficient-data report. It has no exchange, journal, Telegram or service dependency.

## Evaluation and display

The runner compares the development event rate, volatility-distance baseline and a shrinkage estimate by instantaneous side and normalized strike distance. The two-venue executed-pressure and book-confirmation ablation uses matched fit and assessment data. Kalshi bid/ask mid is a separate benchmark with distinct exchange-event and receipt-only tiers. The report includes missing evidence, coverage, flip frequency, Brier score, log loss, low-probability calibration, and the false alerts and catches at a fixed 10% research threshold. Each checkpoint uses its own sample. Wilson intervals are descriptive across markets. Use time-blocked uncertainty and check volatility and time-session stability before comparing candidates for promotion.

At 30 and 15 seconds, an additional matched baseline can project the unknown remainder of the 60-second settlement average under a zero-drift price walk. It requires the original, complete one-second prefix in the capture's optional `brti_partial_samples` field. Each sample needs its original `price`, `event_at`, and `received_at`, and the receipt must precede or equal the decision. The archived crossing path supplies labels only. The projection assumes regular one-second sampling and does not stand in for the official settlement.

For quotes from 1¢ to 20¢, the hypothetical 1-contract calculation uses the observed trailing-side ask, proven displayed depth, stated taker fee and fixed slippage. It has no fill simulation or measured post-decision execution latency. Real after-cost performance requires independent execution evidence.

`display_payload()` supplies leading and trailing side, observed trailing ask, time left, ages, strike distance, model version and update timestamp. A missing or stale BRTI record returns `INSUFFICIENT_DATA`. Both probability fields remain null during research. No dashboard endpoint or Telegram message has been added. After authorization and prospective validation, a separate message could use the labels `BTC LAST 2 MIN FLIP`, `Trailing side`, `Contract ask`, `P(trailing side wins)`, `Time left` and `Status`.

No real export was available for this work. The tests establish software behavior only. Before display or alert integration, obtain the authorized source and matched original captures, freeze a new prospective evaluation, accumulate adequate flip events in each confidence range, and compare with the baselines on identical markets. Reject estimates that fail calibration or whose evidence depends on a narrow period. Additional momentum, regime and order-flow combinations should remain development-only until supported by genuine, independent assessment. Claude can review the offline branch without installing anything. Revert or omit the standalone branch to roll it back.
