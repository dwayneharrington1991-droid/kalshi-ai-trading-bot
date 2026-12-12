"""Engine output interface (schema v1) for ROAD TO 90 research.

Every engine (A–K, MASTER) must emit an EngineOutput before it is used by anything downstream. Validation refuses:
  * unknown engine ids, empty versions, malformed digests;
  * a probability outside [0, 1], or a probability on an abstention;
  * an abstention without a reason;
  * any input received after the decision time (lookahead);
  * emitted_at before decision_t (an output cannot be emitted before the decision it describes).
Each record carries receipt timestamps (when the engine received its inputs) and a canonical SHA-256 digest of its
content, so a later evaluation can detect edits. Research diagnostics only; no alert or order is implied.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from types import MappingProxyType
from typing import Optional

SCHEMA_VERSION = "road90-engine-output/1"
ENGINE_IDS = {"A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "MASTER"}
_DIGEST = re.compile(r"^[0-9a-f]{64}$")


class InterfaceError(ValueError):
    pass


@dataclass(frozen=True)
class EngineOutput:
    engine_id: str
    engine_version: str
    model_digest: Optional[str]
    market_ticker: str
    side: str  # "yes" or "no"
    decision_t: float
    emitted_at: float
    input_receipts: Mapping[str, float] = field(default_factory=dict)  # input name -> receipt epoch seconds
    horizon_s: Optional[int] = None
    probability: Optional[float] = None
    abstain: bool = False
    abstain_reason: Optional[str] = None
    schema: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.input_receipts, Mapping):
            raise InterfaceError("input_receipts must be a mapping")
        object.__setattr__(self, "input_receipts", MappingProxyType(dict(self.input_receipts)))

    def validate(self) -> None:
        if self.schema != SCHEMA_VERSION:
            raise InterfaceError(f"schema {self.schema!r} is not {SCHEMA_VERSION!r}")
        if not isinstance(self.engine_id, str) or self.engine_id not in ENGINE_IDS:
            raise InterfaceError(f"unknown engine_id {self.engine_id!r}")
        if not isinstance(self.engine_version, str) or not self.engine_version.strip():
            raise InterfaceError("engine_version is required")
        if self.model_digest is not None and (not isinstance(self.model_digest, str) or not _DIGEST.fullmatch(self.model_digest)):
            raise InterfaceError("model_digest must be a lowercase SHA-256 hex digest or None")
        if self.side not in ("yes", "no"):
            raise InterfaceError("side must be 'yes' or 'no'")
        if not isinstance(self.market_ticker, str) or not self.market_ticker.strip():
            raise InterfaceError("market_ticker is required")
        if not all(_finite(x) for x in (self.decision_t, self.emitted_at)):
            raise InterfaceError("decision and emission clocks must be finite numbers")
        if self.horizon_s is not None and (type(self.horizon_s) is not int or self.horizon_s <= 0):
            raise InterfaceError("horizon_s must be a positive integer or None")
        if type(self.abstain) is not bool:
            raise InterfaceError("abstain must be a boolean")
        if self.emitted_at < self.decision_t:
            raise InterfaceError("emitted_at is before decision_t")
        for name, received in self.input_receipts.items():
            if not isinstance(name, str) or not name.strip() or not _finite(received):
                raise InterfaceError("input receipt names and clocks must be valid")
            if received > self.decision_t:
                raise InterfaceError(f"input {name!r} received after decision_t (lookahead)")
        if self.abstain:
            if self.probability is not None:
                raise InterfaceError("an abstention cannot carry a probability")
            if not isinstance(self.abstain_reason, str) or not self.abstain_reason.strip():
                raise InterfaceError("an abstention requires abstain_reason")
        else:
            if self.probability is None:
                raise InterfaceError("a non-abstaining output requires a probability")
            if not _finite(self.probability) or not (0.0 <= self.probability <= 1.0):
                raise InterfaceError("probability must be in [0, 1]")

    def canonical_json(self) -> str:
        self.validate()
        payload = {f.name: getattr(self, f.name) for f in fields(self)}
        payload["input_receipts"] = dict(self.input_receipts)
        return json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)

    def digest(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()


def _finite(value) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def make(**kwargs) -> EngineOutput:
    out = EngineOutput(**kwargs)
    out.validate()
    return out
