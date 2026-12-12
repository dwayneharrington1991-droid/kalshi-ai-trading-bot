"""Receipt-time scalp setup features. Quote proxies do not attest to trades."""
from bisect import bisect_right
from dataclasses import dataclass

import numpy as np

from research_lower_price_scalps import asof_quote
from research_scalp import SIDES
from research_scalp_execution_audit import MAX_AGE, price

WINDOWS = (15, 30, 60, 120, 180)
SETUPS = ("sweep_reversal_proxy", "failed_up_breakout", "support_rejection", "resistance_rejection",
          "breakout_pressure", "momentum_exhaustion", "volatility_compression", "volatility_expansion",
          "bid_depth_withdrawal_proxy", "ask_depth_withdrawal_proxy")
FLOW_SETUPS = ("flow_price_divergence", "cross_venue_pressure_agreement", "cross_venue_price_lead_proxy")


@dataclass(frozen=True)
class Observation:
    received: float
    bid: float
    ask: float
    bid_size: float
    ask_size: float


def quote_path(rows, times, side, decision, width):
    earliest = decision - width
    if earliest < 0:
        return []
    quotes = []
    _, ask_size, _, bid_size = SIDES[side]
    for i in range(bisect_right(times, earliest - MAX_AGE), bisect_right(times, decision)):
        row, t = rows[i], times[i]
        bid, ask = price(row, side, t), price(row, side, t, entry=True)
        if bid is None or ask is None:
            continue
        received = t - row["quote_age"]
        if not quotes or received > quotes[-1].received:
            quotes.append(Observation(received, bid, ask, row[bid_size], row[ask_size]))
    if not quotes:
        return []
    starts = [i for i, q in enumerate(quotes) if q.received <= earliest]
    if not starts:
        return []
    path = quotes[starts[-1]:]
    if (path[0].received < earliest - MAX_AGE or path[-1].received < decision - MAX_AGE
            or any(b.received - a.received > MAX_AGE for a, b in zip(path, path[1:]))):
        return []
    return path


def quote_setup(path, decision, width):
    boundary = decision - min(15., width / 3)
    split = bisect_right([q.received for q in path], boundary)
    before, recent = path[:split], path[split:]
    if len(before) < 3 or len(recent) < 3:
        return None
    low = min(q.bid for q in before)
    high = max(q.bid for q in before)
    floor = min(recent, key=lambda q: q.bid)
    top = max(q.bid for q in recent)
    last = recent[-1]
    earlier = before[-1]
    before_motion = abs(np.diff([q.bid for q in before])).sum()
    recent_motion = abs(np.diff([q.bid for q in [earlier, *recent]])).sum()
    before_rate = before_motion / max(1., earlier.received - before[0].received)
    recent_rate = recent_motion / max(1., last.received - earlier.received)
    return tuple(map(float, (
        floor.bid <= low - .015 and last.bid >= low and last.bid_size >= floor.bid_size * 1.5,
        top >= high + .015 and last.bid <= high,
        floor.bid <= low + .005 and last.bid >= low + .02,
        top >= high - .005 and last.bid <= high - .02,
        last.bid >= high + .015 and last.bid_size >= 1.5 * last.ask_size,
        earlier.bid >= before[0].bid + .025 and last.bid <= earlier.bid - .015,
        before_rate > 0 and recent_rate <= .5 * before_rate,
        recent_motion >= .02 and recent_rate >= 2 * max(.0005, before_rate),
        last.bid == earlier.bid and last.bid_size <= .5 * earlier.bid_size,
        last.ask == earlier.ask and last.ask_size <= .5 * earlier.ask_size,
    )))


def flow_setup(flow, now, side, width, bid_change):
    if flow is None or width < 30:
        return None
    split = now - width / 2
    history = [flow[venue].pressure(now - width, split) for venue in ("coinbase", "kraken")]
    recent = [flow[venue].pressure(split, now) for venue in ("coinbase", "kraken")]
    if any(row is None for row in history + recent):
        return None
    sign = 1 if side == "UP" else -1
    net = [row[0] * sign for row in recent]
    returns = [10_000 * sign * (after[1] / before[1] - 1) for before, after in zip(history, recent)]
    return tuple(map(float, (min(net) >= .2 and bid_change <= .005, min(net) >= .2,
                             max(returns) >= 3. and min(returns) <= 1. and bid_change <= .005)))


def complementary_gap(rows, times, side, decision):
    opposite = "DOWN" if side == "UP" else "UP"
    current = asof_quote(rows, times, side, decision)
    other = asof_quote(rows, times, opposite, decision)
    if current is None or other is None:
        return None
    receipts = [x[3]["t"] - x[3]["quote_age"] for x in (current, other)]
    if abs(receipts[0] - receipts[1]) > 1:
        return None
    return current[0] + other[1] - 1., current[1] + other[0] - 1.


def recognize(rows, times, side, decision, opened, flow=None):
    """Named binary detectors and availability on each distinct lookback."""
    quote, pressure = {}, {}
    context = None
    for width in WINDOWS:
        path = quote_path(rows, times, side, decision, width)
        if not path or (signals := quote_setup(path, decision, width)) is None:
            continue
        quote[width] = signals
        pressure_result = flow_setup(flow, opened + decision, side, width, path[-1].bid - path[0].bid)
        if pressure_result is not None:
            pressure[width] = pressure_result
        if width == 60:
            range_ = max(q.bid for q in path) - min(q.bid for q in path)
            context = (int(path[-1].ask * 20), int(decision // 180), int((path[-1].ask - path[-1].bid) > .03),
                       int(min(path[-1].bid_size, path[-1].ask_size) >= 5), int(range_ >= .05))
    gap = complementary_gap(rows, times, side, decision)
    return quote, pressure, gap, context


def group_vector(values, widths):
    return tuple(value for width in widths for value in values[width]) if all(w in values for w in widths) else None
