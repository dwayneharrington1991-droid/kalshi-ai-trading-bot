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
import re
from dataclasses import asdict, dataclass, field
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
    input_receipts: dict = field(default_factory=dict)  # input name -> receipt epoch seconds
    horizon_s: Optional[int] = None
    probability: Optional[float] = None
    abstain: bool = False
    abstain_reason: Optional[str] = None
    schema: str = SCHEMA_VERSION

    def validate(self) -> None:
        if self.schema != SCHEMA_VERSION:
            raise InterfaceError(f"schema {self.schema!r} is not {SCHEMA_VERSION!r}")
        if self.engine_id not in ENGINE_IDS:
            raise InterfaceError(f"unknown engine_id {self.engine_id!r}")
        if not self.engine_version or not self.engine_version.strip():
            raise InterfaceError("engine_version is required")
        if self.model_digest is not None and not _DIGEST.match(self.model_digest):
            raise InterfaceError("model_digest must be a lowercase SHA-256 hex digest or None")
        if self.side not in ("yes", "no"):
            raise InterfaceError("side must be 'yes' or 'no'")
        if not self.market_ticker:
            raise InterfaceError("market_ticker is required")
        if self.emitted_at < self.decision_t:
            raise InterfaceError("emitted_at is before decision_t")
        for name, received in self.input_receipts.items():
            if received > self.decision_t:
                raise InterfaceError(f"input {name!r} received after decision_t (lookahead)")
        if self.abstain:
            if self.probability is not None:
                raise InterfaceError("an abstention cannot carry a probability")
            if not self.abstain_reason:
                raise InterfaceError("an abstention requires abstain_reason")
        else:
            if self.probability is None:
                raise InterfaceError("a non-abstaining output requires a probability")
            if not (0.0 <= self.probability <= 1.0):
                raise InterfaceError("probability must be in [0, 1]")

    def canonical_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))

    def digest(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()


def make(**kwargs) -> EngineOutput:
    out = EngineOutput(**kwargs)
    out.validate()
    return out
