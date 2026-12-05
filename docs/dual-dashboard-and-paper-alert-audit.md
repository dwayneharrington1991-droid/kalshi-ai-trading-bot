# Dual dashboard and paper alert audit

## Dashboard fixes

- The opening client orders states by publication time when a server timestamp is present. A server restart can reset its version counter without freezing the dashboard. Repeated or delayed versions do not renew the rendered state's freshness clock. Older browsers without native abort timeouts use an AbortController timer.
- The Smart Scalp client uses explicit root or /scalp API paths, serializes its polling, aborts a stalled request, and refreshes after reconnection or restoration from the browser cache. Stale or failed responses clear prices and position advice. A paper signal expires at the earlier of its own deadline and the quote's freshness limit.
- Smart Scalp accepts only the two supported forms of its API paths. Manual confirmation requires a browser Origin matching Host, or the exact HTTPS origin configured as `SCALP_PROXY_ORIGIN` for a trusted host-rewriting proxy. Direct loopback HTTP remains supported. A client-supplied forwarded host cannot authorize a write. Tailnet membership and route access remain the deployment's identity boundary. Verify the active Serve configuration and private ACLs before relying on either page.
- The read-only release check verifies distinct HTML for the opening root and the Scalp route. An HTTP 200 with the wrong page fails. This was tested using stubs. Actual Safari/iPad rendering and the installed tailnet configuration have not been inspected.

## Telegram

Mocked opening delivery verified the existing five fields and their order, deduplication across a worker restart, and the next market's alert. No production notifier code was changed. A separate mock demonstrated that the existing opening transport can retry after an ambiguous timeout and attempt to send the same message twice. The ticker claim prevents a second worker step from claiming the opening. It does not make the Telegram transport idempotent.

The fetched upstream reference at `95c7940` contains paper alert previews. A separate paper Telegram transport had not yet been published at that reference. The preview now labels unsupported entries as PAPER / UNVALIDATED, converts expiry to UTC, withholds an executable bid for thin depth, and reports manual target and risk using the modeled after-fee net amounts. None of these tests sent a Telegram message.

For the separate paper sender review, use a temporary ledger and fake transport. Exercise same-market side and fresh quote checks, expiry and rollover just before send, persisted claim and restart recovery, definite provider rejection versus ambiguous acknowledgement, and slow paper delivery while opening delivery remains on schedule. Include decision-to-claim and claim-to-provider-ack latency and preserve unknown outcomes. Keep paper alerts visibly distinct from fills and manual account positions. Actual Telegram latency and delivery require an authorized measurement or private export.

## Accuracy

The corrected SCALP2-G replayer confines both models to the same eligible markets and uses confirmed post-latency execution labels. It handles missing and single-class validation samples, adds calibration bins, and writes only to a new report. A synthetic run exercised all four horizons and both candidate families. Original report files and frozen experiments were preserved.

Claude's archived development benchmark found no demonstrated AUC lift from BTC/order-flow inputs over Kalshi-only features. All paired intervals span zero. The archived human-delay analysis used 3/5/10/15 seconds and produced no after-cost candidate. These results are retrospective. Fresh eligible data are required to compare predictive accuracy, calibration, execution and drawdown under the corrected replay. Obtain timestamped book/size observations, exchange and local receipt clocks, modeled or verified fees, and official settlements. Keep the original SCALP1 test sealed.
