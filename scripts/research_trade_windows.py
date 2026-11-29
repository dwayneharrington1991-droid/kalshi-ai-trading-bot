"""Derive research-only trade features from verified, per-venue raw captures."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import math

from src.signals_display.order_flow_verification import Trade, trade_windows

from research_order_flow_value import TARGETS, _ts

VENUES = {"coinbase": "BTC-USD", "kraken": "BTC/USD"}
RESEARCH_WINDOWS = (1, 5, 15, 60, 300)


def _trade_records(trades, cutoff, start):
    seen = {}
    for row in trades:
        receipt = _ts(row["received_at"], "trade receipt")
        if receipt > cutoff:
            continue
        event = _ts(row["event_at"], "trade event")
        if event > receipt:
            raise ValueError("trade event is after receipt")
        if event <= start:
            continue
        identifier = row["trade_id"]
        try:
            price, btc = Decimal(str(row["price"])), Decimal(str(row["btc"]))
        except InvalidOperation as exc:
            raise ValueError("invalid execution price or quantity") from exc
        if (not isinstance(identifier, str) or not identifier or identifier != identifier.strip()
                or not price.is_finite() or not btc.is_finite() or min(price, btc) <= 0
                or row["aggressor"] not in ("buy", "sell")):
            raise ValueError("invalid execution record")
        fingerprint = (event, row["aggressor"], btc, price)
        if identifier in seen:
            if seen[identifier][0] != fingerprint:
                raise ValueError("conflicting duplicate execution")
            receipt = min(receipt, seen[identifier][1])
        seen[identifier] = (fingerprint, receipt)
    return [Trade(identifier, event.timestamp(), receipt.timestamp(), side, btc)
            for identifier, ((event, side, btc, _), receipt) in seen.items()]


def _venue_features(venue, records, cutoff):
    values = {}
    for seconds, row in trade_windows(records, cutoff).items():
        if seconds not in RESEARCH_WINDOWS:
            continue
        buy, sell = row["buy_btc"], row["sell_btc"]
        values[f"{venue}_buy_{seconds}s"] = float(buy)
        values[f"{venue}_sell_{seconds}s"] = float(sell)
        values[f"{venue}_net_{seconds}s"] = float(row["cvd_change_btc"])
        values[f"{venue}_imbalance_{seconds}s"] = float((buy - sell) / (buy + sell)) if buy + sell else 0.
        values[f"{venue}_count_{seconds}s"] = row["count"]
    previous = sum((trade.btc if trade.aggressor == "buy" else -trade.btc)
                   for trade in records if cutoff - 120 < trade.event_at <= cutoff - 60)
    large = sum((trade.btc if trade.aggressor == "buy" else -trade.btc)
                for trade in records if trade.btc >= 1)
    values[f"{venue}_cvd_acceleration_60s"] = values[f"{venue}_net_60s"] - float(previous)
    values[f"{venue}_large_net_300s"] = float(large)
    if not all(math.isfinite(value) for value in values.values()):
        raise ValueError("execution aggregation overflow")
    return values


def build_trade_family(target, opens_at, decision_at, captures):
    """Return the verified trades family or None for incomplete coverage.

    Each venue provides a normalized BTC spot capture, an independently
    verified continuous trade interval, and raw trade IDs, exchange event
    times, receipt times, taker sides, prices and BTC quantities.
    """
    earliest, latest, _, _ = TARGETS[target]
    opening, cutoff = _ts(opens_at, "market opening"), _ts(decision_at, "decision cutoff")
    if (opening.timestamp() % 900
            or not opening + timedelta(seconds=earliest) <= cutoff <= opening + timedelta(seconds=latest)):
        raise ValueError("decision outside target cutoff")
    start = cutoff - timedelta(seconds=300)
    values = {}
    latest_events = []
    for venue, product in VENUES.items():
        capture = captures.get(venue, {})
        if capture.get("product") != product or capture.get("continuous_coverage") is not True:
            return None
        covered_from = _ts(capture["coverage_started_at"], "coverage start")
        covered_to = _ts(capture["coverage_through_at"], "coverage end")
        covered_at = _ts(capture["coverage_verified_at"], "coverage evidence receipt")
        if not covered_from <= start < covered_to == covered_at == cutoff:
            return None
        records = _trade_records(capture["trades"], cutoff, start)
        if not records:
            return None  # no exchange event timestamp for the freshness gate
        values.update(_venue_features(venue, records, cutoff.timestamp()))
        latest_events.append(max(trade.event_at for trade in records))
    for seconds in (15, 60):
        cb, kr = (values[f"{venue}_net_{seconds}s"] for venue in VENUES)
        values[f"agree_net_{seconds}s"] = int(cb * kr > 0)
    event = datetime.fromtimestamp(min(latest_events), timezone.utc)
    return {"values": values, "quality": "VERIFIED", "continuous_coverage": True,
            "event_at": event.isoformat(), "received_at": cutoff.isoformat(),
            "coverage_started_at": start.isoformat(), "coverage_through_at": cutoff.isoformat()}
