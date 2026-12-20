"""EXPERIMENTAL WATCH notifications (owner 90301). Research only; never a trading signal.

Builds the text for an EXPERIMENTAL — NOT ACTIONABLE notice. It states only observed market conditions. It never
includes a model prediction, target, confidence or probability, because no model is validated yet. Output goes to a
local outbox file. This module never calls Telegram. Sending needs a separately authorized sender.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

OUTBOX = Path(os.path.expanduser("~/.kalshi-research/watch_outbox.jsonl"))
KIND = "EXPERIMENTAL_WATCH"
HEADER = "EXPERIMENTAL — NOT ACTIONABLE"
FORBIDDEN_KEYS = {"probability", "confidence", "target", "target_price", "prediction", "forecast", "expected_appreciation"}


def observed_only(fields: dict) -> dict:
    bad = FORBIDDEN_KEYS & set(fields)
    if bad:
        raise ValueError(f"WATCH must not carry model outputs: {sorted(bad)}")
    return fields


def render(ticker: str, side: str, ask_c: float, band: str, observed: dict) -> str:
    """Observed conditions only. No target, confidence, probability or trade instruction."""
    if side not in ("UP", "DOWN"):
        raise ValueError("side must be UP or DOWN")
    observed_only(observed)
    lines = [
        f"[{HEADER}] Research watch, not a trade signal. Manual trading only. No order is placed.",
        f"Market {ticker}  side {side}  ask {ask_c:.0f}c  band {band}",
        "Observed now:",
    ]
    for k in sorted(observed):
        lines.append(f"  {k}: {observed[k]}")
    lines.append("Model prediction: none. This notice is not validated and carries no accuracy claim.")
    return "\n".join(lines)


def enqueue(text: str, ticker: str, outbox: Path = OUTBOX) -> dict:
    """Append to the local outbox. Nothing is sent. delivered is always False here."""
    rec = {"kind": KIND, "ticker": ticker, "text": text, "delivered": False, "status": "queued_not_sent"}
    outbox.parent.mkdir(parents=True, exist_ok=True)
    with open(outbox, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, sort_keys=True) + "\n")
    return rec
