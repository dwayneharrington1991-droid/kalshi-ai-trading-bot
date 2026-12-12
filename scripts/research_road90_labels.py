"""Label adapter: converter touch labels -> the engine's single-logit binary head.

The engine's models return one logit per sample (squeeze of the last dimension) and are trained on a binary
mid-direction label: 1 if the mid at decision+horizon is above the mid at decision, None on ties or stale data.
The Kalshi converter instead labels each candidate with a touch: hit_{H}s_{T}c is 1 if the executable exit bid
reached entry+T within H seconds, 0 if it did not and the horizon was fully observed, and no label at all when
unresolved. This adapter feeds touch labels to the same single-logit head. It never converts an unresolved
candidate to 0.

Mismatch recorded, not hidden: a mid up-move without a touch of the target is label 1 under mid-direction and
0 under touch; a touch without a mid up-move at the horizon end is 0 under mid-direction and 1 under touch.
"""
from __future__ import annotations

MID_DIRECTION_LABEL = "mid_direction_at_horizon"
TOUCH_LABEL = "exit_bid_touch_within_horizon"
MISMATCH_NOTE = (
    "Touch labels and mid-direction labels disagree on up-moves that do not reach the target and on touches "
    "that reverse before the horizon end. Results from one label are not transferable to the other."
)


def touch_label(candidate: dict, horizon_s: int, target_c: int):
    """1 or 0 when resolved; None when unresolved (never converted to 0)."""
    key = f"hit_{horizon_s}s_{target_c}c"
    v = candidate.get(key)
    if v in (0, 1):
        return int(v)
    return None


def adapt(candidates: list, horizon_s: int, target_c: int):
    """Return (rows, counts): rows are (candidate, y) for resolved candidates only."""
    rows, counts = [], {"resolved": 0, "unresolved_excluded": 0}
    for c in candidates:
        y = touch_label(c, horizon_s, target_c)
        if y is None:
            counts["unresolved_excluded"] += 1
            continue
        rows.append((c, y))
        counts["resolved"] += 1
    return rows, counts
