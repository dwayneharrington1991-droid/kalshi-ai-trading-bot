"""Cumulative volume delta (CVD) from VERIFIED executed-trade fields only. Research only.

Inputs: trade messages with count_fp (size), taker_side ('yes' | 'no') and ts_ms. Order-book deltas are NOT used.
Convention (ASSUMPTION, stated in every output): a trade with taker_side 'yes' is buyer-initiated YES and adds its size;
taker_side 'no' subtracts its size. The field values were verified to agree with the public REST record
(research_road90_trade_verify), but the economic meaning of taker_side is taken from the convention above, not checked
against the exchange documentation.
Causality: the value at time t uses only trades with ts_ms <= t. Block trades are included by default and can be excluded.
"""
from __future__ import annotations

import bisect

CONVENTION = ("ASSUMPTION: taker_side 'yes' = buyer-initiated YES (adds size); 'no' subtracts. Field values verified against "
              "the public REST record; economic meaning not checked against exchange documentation.")


def signed(msg: dict) -> float:
    size = float(msg["count_fp"])
    side = msg.get("taker_side")
    if side == "yes":
        return size
    if side == "no":
        return -size
    raise ValueError(f"unknown taker_side {side!r}")


def cvd_series(trades: list, include_block: bool = True):
    """Return sorted (ts_ms, cumulative_delta) pairs from trade messages."""
    rows = sorted(((int(t["ts_ms"]), signed(t)) for t in trades
                   if include_block or not t.get("is_block_trade")), key=lambda x: x[0])
    out, total = [], 0.0
    for ts, s in rows:
        total += s
        out.append((ts, total))
    return out


def cvd_at(series, ts_ms: int) -> float:
    """CVD known at ts_ms (causal: only trades with ts <= ts_ms)."""
    times = [p[0] for p in series]
    i = bisect.bisect_right(times, ts_ms) - 1
    return 0.0 if i < 0 else series[i][1]
