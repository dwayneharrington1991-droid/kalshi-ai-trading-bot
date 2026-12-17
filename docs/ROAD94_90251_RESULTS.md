# ROAD TO 94 command 90251

## Assessment

The public replay supports further bid-price research. It does not qualify
a FLIP or high-upside BUY signal for Kalshi. The price improvement was measured
on observed quote paths, and its intervals were too narrow. The entry and exit
replay was sensitive to reaction time and incomplete observations.

| Horizon | Markets with complete paths | Complete paths | Peak bid MAE, persistence / pooled / book | Terminal bid MAE, persistence / pooled / book |
|---|---:|---:|---:|---:|
| 15 s | 15 | 457 | 5.60¢ / 5.02¢ / 4.62¢ | 6.75¢ / 6.83¢ / 6.69¢ |
| 30 s | 15 | 387 | 8.85¢ / 7.05¢ / 6.50¢ | 9.80¢ / 9.66¢ / 9.31¢ |
| 60 s | 14 | 267 | 12.72¢ / 9.07¢ / 7.75¢ | 13.00¢ / 12.00¢ / 11.03¢ |
| 120 s | 8 | 107 | 17.13¢ / 10.46¢ / 9.02¢ | 18.38¢ / 16.30¢ / 14.56¢ |

The 120-second peak forecast improved MAE by 1.44¢ (13.7%) over the
pooled baseline and 8.11¢ (47.3%) over persistence. Its nominal middle-80%
interval covered 55.1% of those paths. The 180- and 240-second horizons lacked
fit support, and the 300-second horizon cannot fit after the feature lookback.
The 107 complete paths share just eight markets. The results cover one session.

The 60-second book FLIP identified 2 of 26 eligible events (7.7% recall).
Of six calls across 15 markets (40% coverage), two were correct, two were
false or unusable, and two were unresolved. The 120-second book FLIP identified
2 of 20 eligible events, with five calls (33.3% coverage), zero resolved false
warnings and three unresolved. Counting all warnings, precision was 33.3% and
40.0% respectively. The 40.0% result has a diagnostic unadjusted 95%
interval of 5.3–85.3%. Both had a 12.5-second median gross lead on their two
detections, leaving a modeled 5.5 seconds after the two-second pipeline and
five-second reaction. The 20-second model's one detection had 16 seconds of
gross lead. The frozen quote-only baseline found no usable warning. Only two
sub-10¢ decision rows retained the same-or-better ask in the 20-second
replay at a five-second reaction. Those rows can share a rebound.

For the 120-second book policy at its broadest frozen cut, the five-second
scenario hit 2 of 8 targets (25.0%, diagnostic unadjusted 95% interval
3.2–65.1%), with five stops, one missed entry and zero unresolved. The
quote-only model at the corresponding cut recorded zero hits across seven
attempts. Their alert times differ. The matched evaluation across 171 resolved
decision rows gave Brier scores of 0.1086 (book) and 0.1095 (quote).
The book policy's target hits fell from 2/8 at both 3 and 5 seconds to 1/8
at both 10 and 15 seconds. The five-second mean was +1.63¢ gross and −0.13¢
after an assumed 2¢ round trip. Scenarios with unobserved exits had a lower
missing-outcome bound. Other cuts had occasional positive means on very few
attempts. No after-cost advantage was established.

The run assessed 24 horizon/model/cut cases with four reaction scenarios apiece.
Several cuts gave identical decisions. The 15-second hit heads had no positive
fit labels and degenerated to a constant. The broadest 120-second result is a
descriptive comparison across reported cases. No multiple-comparison-adjusted
qualification is claimed. The stop was a comparator rule shared by all these
policies. There was no independently validated SELL policy, fitted
time-to-target model, or MASTER combination in this run.

The public freeze SHA-256 is
`620a9f9cebf24d2ecf6d3f5873f1a7cdda3e8cdb3e50e09f474c1847c10f195d`.
The assessment SHA-256 is
`4bda821944ad9b27dc5fea0167cefb3dd8914e8c25fbdcd5026251d92fcef09f`.
[Development freeze](results/road94_90251_freeze.json)
[All assessment metrics](results/road94_90251_assessment.json)

## Protocol

The public CC BY 4.0 archive contains 615 Git-verified snapshot files across
50 consecutive Polymarket BTC five-minute markets on April 16, 2026,
07:10–11:20 UTC. The protocol uses actual recorded contract books. It has no
authenticated fills, venue fee history, independent reference price, collector
latency measurement, or verified UP/DOWN mapping for token IDs. Each recorded
token is replayed separately. Market-level policies select at most one alert
at the earliest qualifying second across the observed tokens.
[Archive and license](https://github.com/CronosVirus00/polymarket-BTC5min-database/tree/734d6bbbb2f2b596b6ef0f9957a4ea9bb7d4bf0d)

The first 16 market openings fit the bid models. The next nine fit the
target-hit models using target predictions from the first fit. The next ten
measure development performance and freeze settings. The final 15 provide
chronologically separate assessment within the same session. Decision features
end at the later of the recorded exchange and collector clocks. Decisions
require 30 seconds of continuous usable quotes. No quote outside the five-minute
market supplies an entry, exit, or label.

Six quantiles estimate minimum, peak, and terminal bids. A pooled bid-change
distribution and current-bid persistence are the baselines. The book model's
60th-percentile peak bid supplies a frozen target. Replay requires a target at
least 5 cents above the decision ask and an ask at or below 70 cents. A fresh
same-or-better ask must still be displayed after a modeled two-second pipeline
plus a 3, 5, 10, or 15-second manual delay. A target touch is only credited if a
fresh bid still meets the frozen target after a separate manual delay. Replay
tracks the competing 5-cent stop, deadline mark, missed entries, and unobserved
exits. Fee sensitivity uses assumed round-trip costs of 0, 1, and 2 cents per
filled opportunity. These are quote-based scenarios, with no queue-position
or fill guarantees.

FLIP scoring requires the existing confirmed rebound definition, a warning
at least 10 seconds before onset, and a fresh same-or-better ask before onset
after the modeled delivery and reaction delay. Recall counts distinct token
rebound events. The separate capacity table counts decision rows and can count
the same later rebound multiple times.

## Reproduction

Use an off-box research worker with Python 3.12, NumPy 2.5.5, scikit-learn
1.8.0, SciPy 1.18.1, and PyArrow 26.0.1. Copy the pinned manifest to
`INPUT/inputs.json`. Place the files listed in the manifest in `INPUT/books`
by basename, downloading them from the repository at the pinned public
revision. The runner checks each input file's expected Git blob digest and
size. The manifest SHA-256 is
`422917f11aa51806eb53d0ab7fe05e7982415a1da5c6ae50057c4a2f57e24950`.
Use a fresh local state directory. [Pinned input manifest](results/road94_90251_public_inputs.json)

```bash
export PYTHONPATH="$PWD:$PWD/scripts"
export SLEDGEHAMMER_OFFBOX_WORKER=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
manifest_sha=422917f11aa51806eb53d0ab7fe05e7982415a1da5c6ae50057c4a2f57e24950
freeze_sha=$(python -m research_road94_first_passage freeze \
  --input "$INPUT" --manifest-sha256 "$manifest_sha" --state "$STATE") &&
python -m research_road94_first_passage assess \
  --input "$INPUT" --manifest-sha256 "$manifest_sha" --state "$STATE" \
  --freeze-sha256 "$freeze_sha"
```

## Kalshi handoff

Use the manifest-bound intake in `research_road90.phase_quotes` and its
registered chronological boundaries before running the existing Kalshi FLIP
runner. Preserve the December 17, 2026 18:00 UTC boundary and every overlapping
protected window. Keep the public estimate and any Kalshi estimate separate.
For a matched replay, supply immutable market and side identifiers, raw event
and receipt times, both executable quote sides with depth, continuity and
reconnect evidence, official terms and applicable fees, and a verified
prediction lock if scoring prior live calls. Actual execution and Telegram
latency require their own evidence. The public archive reader accepts its
pinned Polymarket format exclusively. No production or alert integration is
qualified by this experiment.
