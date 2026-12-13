"""Causal latency decomposition for a proposed warning, with fresh entry proof."""
from dataclasses import dataclass
import math

REACTIONS = (3, 5, 10, 15)


@dataclass(frozen=True)
class Clock:
    event: float
    receipt: float
    features_ready: float
    inference_started: float
    inference_finished: float
    delivered: float


@dataclass(frozen=True)
class EntryQuote:
    observed: float
    received: float
    ask: float
    size: float


def _finite(v):
    return type(v) in (int, float) and abs(v) <= 1e12 and math.isfinite(v)


def measure(clock, onset, reaction_s, entry, *, locked_ask, closing, size=1.):
    ticks = (clock.event, clock.receipt, clock.features_ready, clock.inference_started,
             clock.inference_finished, clock.delivered)
    if (not all(_finite(x) for x in (*ticks, onset, locked_ask, closing, size))
            or any(a > b for a, b in zip(ticks, ticks[1:]))
            or onset >= closing or not 0 < locked_ask < 1 or size <= 0 or reaction_s not in REACTIONS):
        raise ValueError("inconsistent warning or reaction clock")
    arrival = clock.delivered + reaction_s
    result = {
        "venue_to_receipt_s": clock.receipt - clock.event,
        "feature_processing_s": clock.features_ready - clock.receipt,
        "inference_queue_s": clock.inference_started - clock.features_ready,
        "inference_s": clock.inference_finished - clock.inference_started,
        "delivery_s": clock.delivered - clock.inference_finished,
        "manual_reaction_s": reaction_s, "remaining_lead_s": onset - arrival,
        "status": "late_or_developing" if arrival >= onset else "entry_unobserved",
    }
    if arrival >= onset or entry is None:
        return result
    if not all(_finite(v) for v in (entry.observed, entry.received, entry.ask, entry.size)):
        raise ValueError("invalid entry receipt")
    if not arrival <= entry.observed <= entry.received < min(onset, closing) or entry.received > arrival + 5:
        return result
    result["status"] = ("usable_with_observed_quote" if 0 < entry.ask <= locked_ask and entry.size >= size
                        else "entry_unexecutable")
    return result
