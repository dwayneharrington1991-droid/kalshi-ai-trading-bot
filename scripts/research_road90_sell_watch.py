"""Intelligent SELL watch (R90-124). DEVELOPMENT ONLY. Research state only: it never sends or suggests an executed order.

sell_watch_state(bid, ask, bid_depth, entry_price, reversal_flag):
  - in_exit_band: executable bid in [0.60, 0.75] (ROAD TO 90 exit target band).
  - watch: True only when in the band AND the bid depth is at least MIN_DEPTH (a thin bid is not a watch).
  - reversal_flag (from a research detector) raises the state to 'WATCH_REVERSAL_RISK' for manual review only.
  - Output is a research label, MANUAL_ONLY=True, with no size, no price instruction and no order fields.
"""
from __future__ import annotations

EXIT_LOW, EXIT_HIGH = 0.60, 0.75
MIN_DEPTH = 10.0
MANUAL_ONLY = True


def sell_watch_state(bid, ask, bid_depth, entry_price=None, reversal_flag: bool = False) -> dict:
    if bid is None or ask is None or not (0.0 < bid < 1.0) or not (0.0 < ask < 1.0):
        return {"state": "NO_BOOK", "watch": False, "manual_only": MANUAL_ONLY}
    in_band = EXIT_LOW <= bid <= EXIT_HIGH
    deep = (bid_depth or 0.0) >= MIN_DEPTH
    if not in_band:
        state = "OUTSIDE_EXIT_BAND"
    elif not deep:
        state = "THIN_BID"
    elif reversal_flag:
        state = "WATCH_REVERSAL_RISK"
    else:
        state = "WATCH_EXIT_BAND"
    return {"state": state, "watch": state.startswith("WATCH"), "in_exit_band": in_band,
            "bid": float(bid), "entry_price": entry_price, "manual_only": MANUAL_ONLY,
            "note": "research state for manual review; not an order or instruction"}
