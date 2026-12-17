# Road to 94 command 90254

## Independent archive and protocol

This study used a new public Polymarket BTC 15-minute archive at
`effe018d9180ed64bbec83a26508184f8ca2cb89`. The outer ZIP is
`datasets/paths/btc_15m__.zip`, SHA-256
`0d6490ef5df2178cfb5dc93d960aafbd1c0227996666e390815b86c25572ec3d`.
The 679 observed July 2026 markets split by UTC date into 270 fit (July 6–12),
25 calibration (July 13–15), and 384 assessment (July 16–19). The earlier April
five-minute assessment from PR #40 stayed outside this study. The loader reads
top quotes and executed trades exclusively. It does not open the embedded
settlement metadata. The July archive predates the provider's August TWAP
change and covers 679 of 1,344 possible market slots. There are four assessment
days and incomplete market coverage.
[Archive, data dictionary and license](https://github.com/govinterset-dotcom/polymarket-algos/tree/effe018d9180ed64bbec83a26508184f8ca2cb89)

Both directly recorded token sides are used. Trades become visible at their
recorded receipt time, with no advance credit for fractional timestamps.
The quote feed has event clocks and best prices, with neither local receipt
timestamps nor depth. The results describe a historical price proxy.
They do not establish live quote availability, executable fills, alert lead,
or after-fee returns. The signed flow uses the archive's aggressor flag and
quantity. It cannot establish independent exchange flow or reconcile trades
by exchange trade ID.

The study compares bid persistence, pooled fit-period bid changes,
quote-only gradient-boosted quantiles, and the same models with signed trade
flow. It measures peak, terminal, and minimum bids separately at
5/10/15/20/30/45/60/90/120/180/240/300 seconds. Terminal outcomes require a
fresh quote at their horizon. Peak and minimum outcomes require an observed
unbroken path with quotes no older than five seconds. Fitting equalizes market
row weight for the two gradient-boosted models. The nominal 80% interval
calibration uses the finite-sample 80th-percentile rank of the maximum
nonnegative interval error per calibration market. It targets simultaneous
coverage of the scored paths in a market, independently for each head and
horizon. Chronological markets can be dependent or nonstationary, so the
finite-sample construction alone does not guarantee coverage on future days.

## Results

| Target | Assessment rows / markets | Persistence MAE | Pooled Q60 MAE | Quote Q60 MAE | Quote + flow Q60 MAE |
|---|---:|---:|---:|---:|---:|
| 15 s peak | 3,579 / 322 | 5.05¢ | 4.54¢ | 4.42¢ | 4.39¢ |
| 20 s peak | 2,713 / 294 | 6.25¢ | 5.43¢ | 5.39¢ | 5.38¢ |
| 120 s terminal | 6,168 / 354 | 15.33¢ | 15.74¢ | 15.69¢ | 15.67¢ |
| 300 s terminal | 4,098 / 332 | 22.48¢ | 23.10¢ | 22.83¢ | 22.61¢ |

The 15- and 20-second peak forecasts improved on the matched price baselines.
Executed flow changed peak MAE by just 0.03¢ and 0.02¢ respectively. Terminal
bid persistence beat both learned models at all 12 horizons. The pooled
baseline nearly tied the short-horizon models at five seconds. Across four
supported horizons for peak and minimum bids and 12 for terminal bid, the
runner scored 60 method-by-target-by-horizon combinations, plus their
persistence comparisons. These are correlated comparisons. No incremental
flow edge or MASTER combination is qualified.

The quote-only 120-second terminal interval covered 76.9% of individual
rows and all scored rows on 111 of 354 markets (31.4%). After calibration,
it covered 96.3% of rows and all scored rows on 285 of 354 markets (80.5%).
Its average width increased from 44.1¢ to 70.2¢. Whole-market coverage varied
with horizon, including 77.8% at 180 seconds and 73.0% at 240 seconds for
the quote model. A narrow and reliable actionable interval remains unproven.

Peak and minimum heads at 30 seconds and longer lacked the fixed support
minimum of 12 markets per phase. The 120-second peak task had 24 complete
assessment paths across nine markets and zero qualifying calibration markets.
None of the five large-move first-passage horizons qualified to run. The
runner leaves those cases unscored. The proxy code freezes the fitted Q60
peak and admits only a predicted move of at least 20¢ and 50% above the
decision ask. Given sufficient data, it separately counts entry repricing,
missing observations, downside first, target decay, and target retention at
each reaction delay. The proxy has no fills or fees. This study produced
no new usable FLIP precision, BUY or SELL precision, exit advantage,
or expectancy estimate. PR #40 remains the prior published FLIP evidence.

[Aggregate results](results/road94_90254_july_price_proxy.json)
[Prior five-minute results](ROAD94_90251_RESULTS.md)

## Reproduce the public research

Use an off-box worker with Python 3.12, NumPy 2.5.5, SciPy 1.18.1,
scikit-learn 1.8.0 and PyArrow 26.0.1. Download the named archive from the
pinned repository revision. The script verifies its full SHA-256, bounds the
archive members, and refuses to replace an existing output.

```bash
export PYTHONPATH="$PWD:$PWD/scripts"
export SLEDGEHAMMER_OFFBOX_WORKER=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python -m research_road94_price_path --archive "$ARCHIVE" --out "$NEW_REPORT"
```

The reported aggregate SHA-256 is
`b517d18a3f09b2d6d81f5d670b387ca1cf1611e09e11d95d769dfd6562427f25`.

## Kalshi handoff for Claude

Keep the existing December 17, 2026 18:00 UTC boundary (11:00 AM MST), protected
windows, and registered freezes. Use a separately registered, completed phase
starting at or after that boundary. No current recording packet was available
in this workspace. The legacy derived-age quote export alone cannot pass the
new explicit clock checks. Do not infer raw quote timestamps from grid time.

Use the existing quote phase manifest and `kalshi.jsonl.gz` market envelope.
A compatible enriched export declares `quote_clock: actual_local_receipt`.
Each quote row supplies observed `t`, explicit `event_t` and `receipt_t`
as seconds since opening, `quote_age`, and both side prices and sizes.
The archive, market identities, and row counts are checked against the
registered phase. Missing intervals remain missing and must be reflected in
the later replay. The new registry section `road94_price_path.models` binds
model names to artifact SHA-256 values.

The separately pinned `road94-kalshi-evidence/1` JSON supplies
`registry_sha256`, `quote_manifest_sha256`, `phase`, and a `markets`
object keyed by market ticker. Each entry supplies `market_metadata`,
`series_metadata`, `rule_received_at`, `rule_fingerprint`,
`official_outcome`, `fees`, and `predictions`. Terms and official outcome
must meet the existing KXBTC15M rule and finalized-receipt formats. The fee
entry binds ticker, multiplier, applicable UTC epoch range and schedule SHA-256.
Evidence pins must come from the recorder and rule owner. The adapter checks
consistency of these pins and fields. It cannot independently authenticate a
claimed receipt, fee source, or append-only recorder. Each logged forecast
carries ticker, side, model, SHA-256, the executable bid target identity, UTC
epoch input cutoff, decision time and lock, and the horizon in seconds.
The prediction list may be empty for a raw quote phase. Such a packet can
support new research, with zero existing live calls to verify.

```bash
python -m research_road94_kalshi_intake --phase "$MATURE_PHASE" \
  --registry "$REGISTRY" --registry-sha256 "$REGISTRY_SHA" \
  --quotes "$QUOTES_DIR" --quotes-sha256 "$QUOTES_MANIFEST_SHA" \
  --evidence "$EVIDENCE_JSON" --evidence-sha256 "$EVIDENCE_SHA"
```

The intake emits counts and digest references. A successful intake is not a
backtest or release authorization. Use validated chronological inputs with
the existing receipt-clock `research_road90_dynamic_flip`,
`research_road90_kalshi_bridge`, and `research_road90_executable_sell`
replays under their own protocols. Confirm recorder continuity, official
fee evidence, model freeze and existing call identity before interpreting
results. No portal, alert, live model, or production change is needed.
