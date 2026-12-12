"""Routes FLIP V1 research candidates through the existing GATED delivery pipeline (command 90208). RESEARCH ONLY.

The predictive gate in research_road90_delivery stays CLOSED. A V1 candidate is sent to the pipeline as a
FLIP_WARNING record; the pipeline must suppress it (validation_gate_closed) and the transport must receive nothing.
Nothing here enables actionable delivery.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_delivery as D  # noqa: E402


def to_delivery_record(ticker: str, decision_t: float, cand: dict) -> dict:
    """A V1 candidate as a delivery record. Flags are the required research values; the kind is gated."""
    return {"kind": "FLIP_WARNING", "market_ticker": ticker, "side": cand["side"], "decision_t": decision_t,
            "horizon_s": 15, "probability": None, "research_only": True, "alert": False, "order": False,
            "validation_status": "NOT VALIDATED"}


def route(pipeline: D.Pipeline, ticker: str, decision_t: float, cand: dict) -> dict:
    return pipeline.deliver(to_delivery_record(ticker, decision_t, cand))
