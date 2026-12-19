"""MASTER online forward-only weight update (research only).

Weights are revised ONLY from outcomes resolved at or before the decision time being scored. The rule is Hedge
(multiplicative weights): w_e <- max(FLOOR, w_e * exp(-ETA * logloss_e)), then renormalized, where logloss_e is the
log loss of engine e's probability for the resolved outcome. Every update is appended to a hash-chained JSONL trail:
each entry records the state before and after, the outcome, the resolution time and the previous entry's hash, so any
edit or deletion is detectable by verify().
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

ETA = 0.5
FLOOR = 0.05
EPS = 1e-6
GENESIS = "0" * 64


def _state_digest(weights: dict) -> str:
    return hashlib.sha256(json.dumps({k: round(v, 12) for k, v in sorted(weights.items())},
                                     sort_keys=True).encode("utf-8")).hexdigest()


class OnlineWeights:
    """Outcomes are queued when they are learned and applied only to decisions at or after their resolution time."""

    def __init__(self, engines, trail: Path | None = None):
        n = len(engines)
        self.engines = list(engines)
        self.weights = {e: 1.0 / n for e in engines}
        self.trail = trail
        self.prev = GENESIS
        self.pending = []           # (resolved_t, decision_t, probs, outcome), not yet applied
        self.last_query_t = -math.inf
        self.applied = 0
        if trail is not None and trail.exists():
            self._replay(trail)

    def update(self, probs: dict, outcome: int, decision_t: float, resolved_t: float) -> None:
        """Record an outcome that resolved at resolved_t for a decision made at decision_t. Not applied yet."""
        if outcome not in (0, 1):
            raise ValueError("outcome must be 0 or 1")
        if resolved_t < decision_t:
            raise ValueError("outcome resolved before its decision time: inconsistent record")
        if set(probs) != set(self.engines):
            raise ValueError("probs must cover exactly the engines in this combiner")
        self.pending.append((resolved_t, decision_t, {e: float(probs[e]) for e in self.engines}, outcome))
        self.pending.sort(key=lambda x: x[0])

    def weights_at(self, decision_t: float) -> dict:
        """Weights for a decision at decision_t: every pending outcome resolved at or before decision_t is applied
        (in resolution order); nothing resolved later can influence the result."""
        if decision_t < self.last_query_t:
            raise ValueError("decisions must be scored in non-decreasing time order")
        self.last_query_t = decision_t
        while self.pending and self.pending[0][0] <= decision_t:
            resolved_t, dt, probs, outcome = self.pending.pop(0)
            self._apply(probs, outcome, dt, resolved_t)
        return dict(self.weights)

    def _apply(self, probs, outcome, decision_t, resolved_t):
        before = dict(self.weights)
        new = {}
        for e, w in before.items():
            p = min(1 - EPS, max(EPS, probs[e]))
            ll = -math.log(p if outcome == 1 else 1 - p)
            new[e] = max(FLOOR, w * math.exp(-ETA * ll))
        s = sum(new.values())
        self.weights = {e: v / s for e, v in new.items()}
        entry = {"decision_t": decision_t, "resolved_t": resolved_t, "applied_at_query_t": self.last_query_t,
                 "outcome": outcome, "probs": probs, "before": before, "after": self.weights, "prev": self.prev}
        entry["hash"] = hashlib.sha256(json.dumps(entry, sort_keys=True).encode("utf-8")).hexdigest()
        self.prev = entry["hash"]
        self.applied += 1
        if self.trail is not None:
            with open(self.trail, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, sort_keys=True) + "\n")


def verify(trail: Path) -> tuple[bool, str]:
    prev = GENESIS
    if not trail.exists():
        return True, "empty trail"
    for i, line in enumerate(trail.read_text(encoding="utf-8").splitlines()):
        e = json.loads(line)
        if e["prev"] != prev:
            return False, f"chain broken at entry {i}"
        body = {k: v for k, v in e.items() if k != "hash"}
        if hashlib.sha256(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest() != e["hash"]:
            return False, f"entry {i} altered"
        prev = e["hash"]
    return True, f"{i + 1} entries verified"


def _replay(self, trail: Path):
    for line in trail.read_text(encoding="utf-8").splitlines():
        e = json.loads(line)
        self.weights = {k: float(v) for k, v in e["after"].items()}
        self.prev = e["hash"]
        self.applied += 1


OnlineWeights._replay = _replay
