"""Position-bound experimental SELL WATCH using the executable-exit benchmark.

The modeled value is wait-policy net minus early-exit net for one contract.
Current book economics remain conditional on the displayed bid and never
stand in for a delayed execution receipt or a completed trade.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from research_lower_price_scalps import asof_quote
from research_road90_executable_sell import continuous_bid_path, sell_features
from research_road90_monitor_artifact import (
    Head, book_prefix, context_vector, freeze_head, load_head, market_clock, number, quote_record, result,
)
from research_scalp import SIDES, fee
from research_scalp_execution_audit import ARRIVAL_WINDOW, MAX_AGE


FEATURES = ("bid", "spread", "imbalance", "log_bid_size", "bid_minus_paid", "peak_minus_bid", "delta_bid_30",
            "missing_delta_bid_30", "target_minus_bid", "elapsed_fraction", "remaining_fraction", "quote_age")
CONTEXT = ("additional_target_probability", "covered_orderflow_change", "wall_depletion", "reversal_risk",
           "liquidity_change", "forecast_uncertainty")


@dataclass(frozen=True)
class Position:
    position_id: str
    market_ticker: str
    side: str
    opened_at: float
    close_t: float
    decision_t: float
    entry_t: float
    paid: float
    quantity: float
    entry_fee: float
    fee_multiplier: float
    origin: str = "hypothetical"


def freeze(settings, fit_rows, calibration_rows, independent_rows, evidence_sha256, *, augmented=False):
    if settings.get("family") != "sell":
        raise ValueError("SELL requires a SELL artifact")
    return freeze_head(settings, FEATURES + (CONTEXT if augmented else ()),
                       fit_rows, calibration_rows, independent_rows, evidence_sha256)


def load(path: Path, expected_digest, *, augmented=False):
    return load_head(path, expected_digest, "sell", FEATURES + (CONTEXT if augmented else ()))


def _valid_position(pos, decision_at):
    return (market_clock(pos.market_ticker, pos.side, pos.opened_at, pos.close_t, pos.decision_t)
            and isinstance(pos.position_id, str) and bool(pos.position_id.strip())
            and number(pos.entry_t, pos.decision_t, decision_at) and pos.entry_t < pos.close_t
            and number(pos.quantity, 1e-6, 100_000) and number(pos.paid, .0001, .70)
            and number(pos.entry_fee, 0, pos.quantity) and number(pos.fee_multiplier, 0, 10)
            and pos.origin in ("hypothetical", "confirmed_manual_fill"))


def assess(pos: Position, decision_at, rows, head: Head | None, *, context=None):
    """Return one current recommendation or an explicit research abstention."""
    horizon = head.settings["horizon_s"] if head else None
    out = result("SELL_WATCH", pos.market_ticker, pos.side, decision_at, pos.close_t, horizon, head)
    out.update(position_id=pos.position_id, origin=pos.origin, conditional_net=None, expected_net=None,
               held_minus_early_net=None, filled_quantity=None, executable_depth_status=None, notional_slippage=None)
    if (not market_clock(pos.market_ticker, pos.side, pos.opened_at, pos.close_t, decision_at)
            or not _valid_position(pos, decision_at)):
        return {**out, "abstention_reason": "INVALID_OR_UNMATCHED_POSITION"}
    cut = decision_at - pos.opened_at
    prefix = book_prefix(rows, cut)
    times = [row["t"] for row in prefix or ()]
    quote = asof_quote(prefix, times, pos.side, cut) if prefix else None
    if quote is None:
        return {**out, "abstention_reason": "STALE_OR_INVALID_BOOK"}
    out["quote"] = quote_record(quote, pos.side, pos.opened_at)
    bid = out["quote"]["bid"]
    filled_quantity = min(pos.quantity, out["quote"]["bid_size"])
    out["filled_quantity"] = filled_quantity
    out["executable_depth_status"] = "FULL" if filled_quantity == pos.quantity else "PARTIAL"
    if filled_quantity == pos.quantity:
        out["conditional_net"] = round(pos.quantity * (bid - pos.paid) - pos.entry_fee
                                       - fee(bid, pos.quantity, pos.fee_multiplier), 10)
    if not head or not head.qualified or head.evaluated_through >= pos.opened_at:
        return {**out, "abstention_reason": "NO_QUALIFIED_PINNED_HEAD"}
    if (head.settings["family"] != "sell" or head.features not in (FEATURES, FEATURES + CONTEXT)):
        return {**out, "abstention_reason": "WRONG_HEAD"}
    if pos.quantity != 1 or filled_quantity != pos.quantity:
        return {**out, "abstention_reason": "UNSUPPORTED_SIZE_OR_INSUFFICIENT_DEPTH"}
    decision = pos.decision_t - pos.opened_at
    deadline = decision + horizon
    delay = head.settings["delay_s"]
    target = head.settings["target"]
    if deadline + delay + ARRIVAL_WINDOW >= 900 or cut >= deadline or target <= pos.paid:
        return {**out, "abstention_reason": "OUTSIDE_REGISTERED_EXIT_WINDOW"}
    if (cut - decision) < 60 or (cut - decision) % 30 != 0:
        return {**out, "abstention_reason": "NOT_A_TRAINED_CHECKPOINT"}
    path_t, bids, through = continuous_bid_path(prefix, times, pos.side, pos.entry_t - pos.opened_at, cut)
    if not path_t or through < cut:
        return {**out, "abstention_reason": "INCOMPLETE_EXECUTABLE_PATH"}
    # The benchmark trains on opportunities still open under the fixed target/stop.
    if any(value >= target - 1e-9 or value - pos.paid - pos.entry_fee - fee(value, 1, pos.fee_multiplier)
           <= -.10 + 1e-9 for value in bids):
        return {**out, "abstention_reason": "REFERENCE_EXIT_ALREADY_TRIGGERED"}
    values = sell_features(prefix, times, pos.side, cut, decision, deadline, pos.paid, target, max(pos.paid, *bids))
    if head.features == FEATURES + CONTEXT:
        extra = context_vector(context, pos.market_ticker, pos.side, decision_at, CONTEXT)
        if extra is None:
            return {**out, "abstention_reason": "MISSING_CAUSAL_CONTEXT"}
        values = (*values, *extra)
    edge = head.predict(tuple(float(v) for v in values))
    if edge is None:
        return {**out, "abstention_reason": "OUT_OF_DISTRIBUTION"}
    if edge >= -head.settings["threshold"]:
        return {**out, "held_minus_early_net": edge, "abstention_reason": "WAIT_POLICY_NOT_WORSE"}
    return {**out, "eligible": True, "held_minus_early_net": edge, "manual_delay_s": delay}


def mature(pos: Position, trigger_at, delay, observation_cut, rows):
    """Reconcile one delayed candidate against the first eligible independent bid receipt.

    The evaluated simulator is top-book only. Partial fill net refers to the
    executed slice, not a closing position. A never-observed quote is unresolved.
    """
    if (delay not in (3, 5, 10, 15) or not _valid_position(pos, trigger_at)
            or not number(observation_cut, trigger_at) or trigger_at >= pos.close_t):
        raise ValueError("invalid delayed SELL reconciliation")
    earliest = trigger_at + delay - pos.opened_at
    end = min(earliest + ARRIVAL_WINDOW, 899.999)
    cut = observation_cut - pos.opened_at
    if earliest > end:
        return {"status": "EXPIRED", "filled_quantity": 0., "remaining_quantity": pos.quantity, "net": None}
    window = book_prefix(rows, min(cut, end))
    _, _, bid_key, size_key = SIDES[pos.side]
    ask_key = SIDES[pos.side][0]
    for sample in window or []:
        offset, age = sample["t"], sample.get("quote_age")
        if offset < earliest or not number(age, 0, MAX_AGE) or offset - age < earliest:
            continue
        raw_qty, bid = sample.get(size_key), sample.get(bid_key)
        if not number(raw_qty, 1e-6) or not number(bid, .0001, .9999):
            continue
        if not number(sample.get(ask_key), bid, .9999):
            continue
        qty = min(pos.quantity, raw_qty)
        net = qty * (bid - pos.paid) - pos.entry_fee * (qty / pos.quantity) - fee(bid, qty, pos.fee_multiplier)
        remaining = float(Decimal(str(pos.quantity)) - Decimal(str(qty)))
        return {"status": "FULL" if remaining == 0 else "PARTIAL", "filled_quantity": qty,
                "remaining_quantity": remaining, "bid": bid, "observed_at": pos.opened_at + offset,
                "quote_received_at": pos.opened_at + offset - age,
                "net": round(net, 10), "fee_multiplier": pos.fee_multiplier}
    status = "PENDING" if cut < end else "UNRESOLVED"
    return {"status": status, "filled_quantity": 0., "remaining_quantity": pos.quantity, "net": None}


def replay_pair(pos: Position, rows, head: Head, *, context_by_time=None):
    """Compare the adaptive policy and target/stop on the same pre-existing position."""
    if not _valid_position(pos, pos.entry_t) or head.settings["family"] != "sell":
        raise ValueError("invalid matched SELL replay")
    decision = pos.decision_t - pos.opened_at
    deadline = decision + head.settings["horizon_s"]
    target, delay = head.settings["target"], head.settings["delay_s"]
    if deadline + delay + ARRIVAL_WINDOW >= 900 or target <= pos.paid:
        raise ValueError("invalid matched SELL exit window")
    prefix = book_prefix(rows, 899.999999)
    if prefix is None:
        raise ValueError("invalid matched SELL receipt times")
    path_t, bids, through = continuous_bid_path(prefix, [r["t"] for r in prefix], pos.side,
                                                pos.entry_t - pos.opened_at, deadline)
    baseline_trigger = next((t for t, bid in zip(path_t, bids) if bid >= target - 1e-9 or
                             bid - pos.paid - pos.entry_fee - fee(bid, 1, pos.fee_multiplier) <= -.10 + 1e-9),
                            deadline if through == deadline else None)
    adaptive = None
    boundary = through if baseline_trigger is None else baseline_trigger
    for offset in range(60, head.settings["horizon_s"], 30):
        cut = decision + offset
        if cut >= boundary:
            break
        now = pos.opened_at + cut
        decision_row = assess(pos, now, prefix, head, context=(context_by_time or {}).get(now))
        if decision_row["eligible"]:
            adaptive = cut
            break
    def observed(trigger):
        if trigger is None:
            return {"status": "UNRESOLVED_PATH", "net": None}
        return mature(pos, pos.opened_at + trigger, delay, pos.close_t, prefix)

    fixed = observed(baseline_trigger)
    adjusted = observed(adaptive if adaptive is not None else baseline_trigger)
    delta = (round(adjusted["net"] - fixed["net"], 10)
             if fixed["status"] == adjusted["status"] == "FULL" else None)
    return {"position_id": pos.position_id, "matched_target_stop": fixed, "adaptive": adjusted,
            "adaptive_triggered": adaptive is not None, "full_fill_delta": delta}
