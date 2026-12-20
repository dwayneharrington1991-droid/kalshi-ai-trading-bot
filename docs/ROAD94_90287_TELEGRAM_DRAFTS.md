# ROAD 94 — 90287 Telegram drafts (NOT SENT)

Status: drafts only. Nothing has been sent. Sending requires explicit owner authorization.

## 1. Existing FLIP WARNING policy (for owner decision)
- The 2026-12-02 policy (docs/ROAD94_P0-15_TELEGRAM_READINESS.md) refuses FLIP WARNING by kind.
- A FLIP WARNING may be sent only after independent validation passes the registered gates
  (precision, false warnings, lead time, after-fee executable appreciation). No validation has passed.
- Decision needed from owner: whether to lift the FLIP WARNING refusal at all, and under what validation gate.

## 2. EXPERIMENTAL WATCH notification (separate from validated actionable signals)
Draft text (not sent, not actionable):
```
[EXPERIMENTAL WATCH - RESEARCH ONLY - NOT A TRADE SIGNAL]
Market: {ticker}  Side: {UP|DOWN}  Ask: {ask_c}c  Band: {band}
Observed price state only. No validated precision, no after-fee result, no forecast.
Manual trading only. No order is placed. Experimental BUY alerts remain paused.
```
- Requires: owner approval of the WATCH kind, and a separate kind code so it cannot be confused with FLIP WARNING.
- Contains no credentials, no account data, no accuracy claim.
