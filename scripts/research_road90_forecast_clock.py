"""Verified elapsed-time adapter contract for offline Engine D comparisons."""
import math

LIMIT = {"chronos_bolt": 64, "chronos2": 1024, "tirex": 64, "timesfm": 128}
MIN_CONTEXT = 64


def prepare(model, observations, decision, horizon_seconds, cadence_seconds):
    """Bind native steps to fresh real observations. Never interpolate missing receipts."""
    if model not in LIMIT or not all(type(x) is int and x > 0 for x in (horizon_seconds, cadence_seconds)):
        raise ValueError("invalid Engine D time bases")
    steps, remainder = divmod(horizon_seconds, cadence_seconds)
    if remainder or not 1 <= steps <= LIMIT[model]:
        return {"status": "UNSUPPORTED_NATIVE_HORIZON", "steps": None}
    if not math.isfinite(decision):
        raise ValueError("invalid decision time")
    if len(observations) < MIN_CONTEXT:
        return {"status": "INSUFFICIENT_CONTEXT", "steps": steps}
    times, values = zip(*observations)
    if (not all(math.isfinite(t) and t <= decision for t in times) or
            any(not math.isfinite(x) or not 0 < x < 1 for x in values)):
        return {"status": "INVALID_OR_FUTURE_INPUT", "steps": steps}
    if decision - times[-1] > min(5, cadence_seconds):
        return {"status": "STALE_CONTEXT", "steps": steps}
    if not math.isclose(decision, times[-1], rel_tol=0., abs_tol=.05):
        return {"status": "DECISION_NOT_ALIGNED", "steps": steps}
    if any(not math.isclose(b - a, cadence_seconds, rel_tol=0., abs_tol=.05)
           for a, b in zip(times, times[1:])):
        return {"status": "GAP_OR_INCONSISTENT_CADENCE", "steps": steps}
    return {"status": "READY", "steps": steps, "observed_context": list(values),
            "latest_receipt": times[-1], "elapsed_target": decision + horizon_seconds}
