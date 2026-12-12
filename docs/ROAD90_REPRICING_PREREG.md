# Exchange-to-Kalshi repricing delay — PRE-REGISTRATION (commands 90216, 90218; R90-236)

Committed BEFORE any Kalshi-vs-venue comparison is computed. Purpose: DESCRIPTIVE reporting only, on protected
recordings, as authorized by 90218. No training, tuning, calibration, feature selection, model selection, promotion or
threshold optimisation. Results must not influence the design or selection of actionable prediction models.

## Question
Does a Bitcoin venue's 1-second price move precede the matching Kalshi contract-mid move, and by how many whole seconds?

## Data
- Kalshi mid: best YES bid and ask from the recorder's order-book replay (research_road90_book), per market, on a
  1-second grid (forward-filled at most 5 s; older values missing). YES side only.
- Venue price: the 1-second last-price rows of the local capture for each venue (OKX, Bitstamp, Binance.US), and
  Coinbase (crossmarket capture). Kraken: no existing trade collector is in the repo; it is NOT measured.
- Overlap: only seconds where both the recording and the venue capture exist are used. Current overlap is limited
  (the venue capture began 23:23 UTC on 12 Dec 2026). Results are reported with the overlap length and n.

## Lags and statistics (fixed here)
- Integer lags L = 1, 2, ..., 120 seconds, all of them (none skipped). Sub-second lags: unsupported (1-second data).
- Statistic: Pearson correlation between venue 1-s log return at t and Kalshi 1-s log return at t+L.
- Multiple comparisons: Bonferroni over 120 lags x each venue tested (two-sided alpha 0.05).
- Serial correlation: effective n = n / (1 + 2 x 10 s) (conservative block).
- Timestamp quality: venue receipt-minus-exchange median reported per venue; a venue whose median receipt lag exceeds
  the Kalshi side's by more than 1 s is flagged, and its lead is not reported as genuine leadership.
- A "venue leads Kalshi by L s" claim is made only when the lag-L correlation passes the corrected threshold with the
  correct sign. Otherwise "no clear delay". Negative correlations are reported as such, not as leads.

## Reporting
- Every lag 1..120 s and every venue, side by side; n, correlation, corrected threshold, verdict.
- Underpowered result is stated as such when the overlap is shorter than the longest lag plus the effective-n needs.
- Results stored locally. Nothing is sent to Telegram. No protected result is used to choose lags, venues or thresholds.

## Not claimed
No actionable signal, no calibrated probability, no profitability, no forecast accuracy. Kraken not measured.
