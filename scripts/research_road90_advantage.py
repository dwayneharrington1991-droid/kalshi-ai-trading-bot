"""Automatic advantage-testing pipeline (commands 90217, 90219, 90220). RESEARCH ONLY; fails closed.

Flow:  discovery (eligible data only) -> register (pre-registered test) -> shadow predictions (recorded before outcomes)
       -> fresh-outcome comparison against the baseline -> preserved result (success or failure).
Hard rules enforced in code:
- Discovery may use only data whose time span does NOT overlap a protected window, and is refused entirely before the
  conservative protection end (2026-12-17T18:00Z) when the window is not provably clear.
- A candidate must be registered (hashed spec) BEFORE its shadow predictions exist; predictions made earlier are rejected.
- Only outcomes observed AFTER registration count. Protected results never enter selection.
- Results are appended, never overwritten; failed candidates stay in the log.
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, asdict, field
from datetime import datetime, timezone
from pathlib import Path

PROTECTED_END = datetime(2026, 12, 17, 18, 0, tzinfo=timezone.utc).timestamp()
EVAL_START = datetime(2026, 12, 12, 0, 0, tzinfo=timezone.utc).timestamp()   # December 12-17 evaluation window
PROTECTED_FILE = Path.home() / ".kalshi-research" / "protected_windows.json"
REGISTRY = Path.home() / ".kalshi-research" / "advantage" / "registry.jsonl"


def _protected_windows() -> list:
    try:
        raw = json.loads(PROTECTED_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [(0.0, float("inf"))]          # unreadable protection file: treat everything as protected (fail closed)
    return [(float(a), float(b)) for a, b in raw]


def discovery_allowed(data_start: float, data_end: float) -> tuple:
    """-> (allowed, reason). Refuses any data overlapping a protected window or the conservative protection end."""
    if data_end >= EVAL_START and data_start < PROTECTED_END:   # the whole Dec 12 to Dec 17 18:00Z span is protected
        return False, "overlaps_evaluation_window"
    for a, b in _protected_windows():
        if data_start < b and data_end > a:
            return False, "overlaps_protected_window"
    return True, "eligible"


@dataclass
class Candidate:
    name: str
    hypothesis: str
    data_source: str
    discovery_start: float
    discovery_end: float
    target: str                     # e.g. FLIP_WARNING, BUY_SIGNAL, SELL_SIGNAL, FIRST_6_MIN, FINAL_5_MIN, MASTER_AI
    horizons_s: list = field(default_factory=list)
    test_spec: str = ""             # the pre-registered comparison: metrics, lags, thresholds
    registered_at: float = 0.0
    spec_sha256: str = ""


def register(c: Candidate, registry: Path = REGISTRY) -> dict:
    ok, reason = discovery_allowed(c.discovery_start, c.discovery_end)
    if not ok:
        return {"status": "refused", "reason": reason}
    if not (c.name and c.hypothesis and c.target and c.horizons_s and c.test_spec):
        return {"status": "refused", "reason": "incomplete_spec"}
    c.registered_at = time.time()
    body = {k: v for k, v in asdict(c).items() if k != "spec_sha256"}
    c.spec_sha256 = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    registry.parent.mkdir(parents=True, exist_ok=True)
    with open(registry, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(asdict(c)) + "\n")
    return {"status": "registered", "name": c.name, "spec_sha256": c.spec_sha256, "registered_at": c.registered_at}


def count_fresh(predictions: list, outcomes: dict, registered_at: float) -> dict:
    """predictions: dicts with made_at, horizon_s, direction_pred (+1/-1/0), target_hit_pred (bool) and key 'id'.
    outcomes: id -> dict(observed_at, direction_actual, target_hit). Only predictions made AFTER registration and
    outcomes observed AFTER the prediction count; anything else is excluded and counted."""
    used, excluded = 0, {"before_registration": 0, "no_outcome": 0, "outcome_not_after_prediction": 0}
    hits = dirs = 0
    for p in predictions:
        if p["made_at"] < registered_at:
            excluded["before_registration"] += 1
            continue
        o = outcomes.get(p["id"])
        if o is None:
            excluded["no_outcome"] += 1
            continue
        if o["observed_at"] <= p["made_at"]:
            excluded["outcome_not_after_prediction"] += 1
            continue
        used += 1
        dirs += int(p["direction_pred"] == o["direction_actual"])
        hits += int(bool(p["target_hit_pred"]) == bool(o["target_hit"]))
    return {"used": used, "directional_correct": dirs, "target_hit_correct": hits, "excluded": excluded}
