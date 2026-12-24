"""Offline admission contract for independently qualified FLIP warning text."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re

from research_road90_phase2_master_runner import _num, _pinned
from research_road94_flip_appreciation import TARGET, economic_target
from research_road94_horizon_kalshi import high_upside
from research_road94_kalshi_intake import DIGEST
from research_road94_selective import GOAL, MIN_DAYS, MIN_MARKETS, lower_bound
from scalp_alert_preview import contract_percent


@dataclass(frozen=True)
class Warning:
    market: str
    side: str
    model: str
    model_sha256: str
    market_open: float
    market_close: float
    decision_at: float
    input_cutoff: float
    source_receipt_at: float
    emitted_at: float
    available_at: float
    quote_receipt_at: float
    entry: float
    bid: float
    displayed_size: float
    target: float
    probability: float
    onset_s: float
    time_to_target_s: float
    horizon_s: int
    expires_at: float
    fee_multiplier: float


@dataclass(frozen=True)
class Qualification:
    model: str
    model_sha256: str
    valid_from: float
    valid_until: float
    threshold: float
    horizon_s: int
    slippage: float
    delivery_budget_s: float
    reaction_s: float


def load_qualification(path: Path, digest: str, now: float):
    """Read a separately approved, digest-pinned assessment attestation."""
    value = json.loads(_pinned(path, digest, 128_000))
    if (value.get("schema") != "road94-flip-qualification/1" or value.get("status") != "APPROVED_FOR_REVIEWED_DELIVERY"
            or value.get("target") != TARGET or value.get("cohort") != "HIGH_UPSIDE"
            or value.get("assessment") != "INDEPENDENT_KALSHI_WITH_COSTS"
            or not isinstance(value.get("model"), str) or not value["model"]
            or any(not isinstance(value.get(key), str) or not DIGEST.fullmatch(value[key])
                   for key in ("model_sha256", "assessment_sha256", "registry_sha256"))):
        raise ValueError("invalid warning qualification identity")
    counts = ("warning_markets", "utc_days", "hits", "misses", "unresolved")
    if any(type(value.get(key)) is not int or value[key] < 0 for key in counts):
        raise ValueError("invalid independent assessment counts")
    warnings, hits = value["warning_markets"], value["hits"]
    measures = ("conservative_lower_bound", "net_lower_bound_dollars", "threshold", "valid_from",
                "valid_until", "assessment_ended", "slippage", "delivery_budget_s", "reaction_s")
    if (not all(_num(value.get(key)) for key in measures)
            or warnings < MIN_MARKETS or not MIN_DAYS <= value["utc_days"] <= warnings
            or hits + value["misses"] + value["unresolved"] != warnings
            or not GOAL <= value["conservative_lower_bound"] <= hits/warnings
            or lower_bound(hits, warnings) < GOAL or value["net_lower_bound_dollars"] <= 0
            or not 0 < value["threshold"] <= 1 or not 0 <= value["slippage"] <= .05
            or not 0 <= value["delivery_budget_s"] <= 5 or value["reaction_s"] not in (3, 5, 10, 15)
            or type(value.get("horizon_s")) is not int or not 5 <= value["horizon_s"] <= 300
            or not _num(now) or not value["assessment_ended"] < value["valid_from"] <= now < value["valid_until"]):
        raise ValueError("qualification evidence or release window is insufficient")
    return Qualification(**{field: value[field] for field in Qualification.__dataclass_fields__})


def warning_preview(w: Warning, q: Qualification, now: float):
    """Return text and last send time for a caller-controlled reviewed delivery."""
    numbers = (now, w.market_open, w.market_close, w.decision_at, w.input_cutoff, w.source_receipt_at,
               w.emitted_at, w.available_at, w.quote_receipt_at, w.entry, w.bid, w.displayed_size,
               w.target, w.probability, w.onset_s, w.time_to_target_s, w.expires_at, w.fee_multiplier)
    if (not all(map(_num, numbers)) or not re.fullmatch(r"KXBTC15M-[A-Z0-9-]{1,40}", w.market)
            or w.side not in ("UP", "DOWN")
            or (w.model, w.model_sha256) != (q.model, q.model_sha256) or not q.valid_from <= w.decision_at <= now < q.valid_until
            or w.market_close - w.market_open != 900 or type(w.horizon_s) is not int or w.horizon_s != q.horizon_s
            or not w.market_open <= w.quote_receipt_at <= w.source_receipt_at <= w.input_cutoff <= w.decision_at
            <= w.emitted_at <= w.available_at <= now or w.decision_at + w.horizon_s >= w.market_close
            or not 0 < w.onset_s <= w.time_to_target_s <= w.horizon_s
            or not q.threshold <= w.probability <= 1 or not 0 < w.bid <= w.entry or w.displayed_size < 1
            or not 0 <= w.fee_multiplier <= 10 or not high_upside(w.entry, w.target)
            or not economic_target(w.entry, w.target, w.fee_multiplier, q.slippage)):
        return None
    latest_entry = min(w.expires_at, w.quote_receipt_at + 5, w.source_receipt_at + 5,
                       w.decision_at + w.onset_s - 10, w.market_close, q.valid_until)
    # Quote freshness applies to delivery. Expected usable lead also reserves
    # manual reaction time after delivery. This is a forecast budget.
    last_send = min(latest_entry, w.decision_at + w.onset_s - 10 - q.reaction_s) - q.delivery_budget_s
    if now >= last_send:
        return None
    return {
        "market": w.market, "side": w.side, "decision_at": w.decision_at,
        "model": w.model, "model_sha256": w.model_sha256,
        "warning_key": (w.market, w.side, w.decision_at, w.horizon_s, w.model_sha256),
        "input_cutoff": w.input_cutoff, "source_receipt_at": w.source_receipt_at, "emitted_at": w.emitted_at,
        "available_at": w.available_at, "expected_entry": w.entry, "target": w.target,
        "quote_receipt_at": w.quote_receipt_at, "time_to_target_s": w.time_to_target_s,
        "probability": w.probability, "send_before": last_send,
        "text": (f"FLIP WARNING — {w.side} · {w.market}\n"
                 f"{contract_percent(w.entry)} | Dynamic target {contract_percent(w.target)}\n"
                 f"Estimated reversal {w.onset_s:g}s | Time to target {w.time_to_target_s:g}s"),
    }
