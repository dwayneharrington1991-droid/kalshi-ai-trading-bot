"""Research delivery pipeline logic, tested against a MOCK transport only (research only; no alert, no order).

Stages for one research record:
  1. refuse: flags must be research_only=true, alert=false, order=false (shared rule with the transport)
  2. route: only the kinds in ROUTES are research deliveries; anything else is refused
  3. stale: suppressed when now - decision_t exceeds the kind's max age (parameters are research settings, not validated)
  4. dedupe: one delivery per (kind, market, side, decision_t bucket); a FAILED delivery does not consume the key
  5. format: plain text that carries the research label and the record's own numbers; no trade wording
  6. send via the injected transport; latency = send time - decision_t, measured with the injected clock
Results are returned as dicts so the caller can log them; nothing is written here.
"""
from __future__ import annotations

from dataclasses import dataclass, field

REQUIRED = {"research_only": True, "alert": False, "order": False}
ROUTES = {"SCALP_CALL": "research", "SELL_WATCH": "research", "FLIP_WARNING": "research"}
MAX_AGE_S = {"SCALP_CALL": 10.0, "SELL_WATCH": 20.0, "FLIP_WARNING": 5.0}
DEDUPE_BUCKET_S = 5.0
LABEL = "RESEARCH ONLY - NOT A TRADE INSTRUCTION"
# Predictive kinds stay DISABLED until their validation gate passes (90168/90175). Default: closed.
PREDICTIVE_KINDS = {"SCALP_CALL", "SELL_WATCH", "FLIP_WARNING"}


@dataclass
class MockTransport:
    fail_next: int = 0
    sent: list = field(default_factory=list)

    def send(self, text: str) -> str:
        if self.fail_next > 0:
            self.fail_next -= 1
            raise RuntimeError("mock transport failure")
        self.sent.append(text)
        return "ok"


def format_three_line(rec: dict) -> str:
    """Three lines (90195): research label; kind, market, side, research probability and horizon; validation status.
    The validation line is taken from the record and defaults to NOT VALIDATED. No accuracy or profit is stated."""
    p = rec.get("probability")
    pct = "n/a" if p is None else f"{100 * p:.1f}%"
    validation = rec.get("validation_status", "NOT VALIDATED")
    return (f"{LABEL}\n"
            f"{rec['kind']} {rec['market_ticker']} {rec['side']} p={pct} h={rec.get('horizon_s')}s\n"
            f"validation: {validation}")


class Pipeline:
    def __init__(self, transport, clock, predictive_enabled: bool = False):
        self.transport = transport
        self.clock = clock
        self.predictive_enabled = predictive_enabled   # set only after the relevant validation gate passes
        self.delivered_keys: set = set()
        self.latencies: list = []

    @staticmethod
    def key(rec: dict):
        return (rec["kind"], rec["market_ticker"], rec["side"], int(rec["decision_t"] // DEDUPE_BUCKET_S))

    @staticmethod
    def format(rec: dict) -> str:
        p = rec.get("probability")
        pct = "n/a" if p is None else f"{100 * p:.1f}%"
        return (f"{LABEL}\n{rec['kind']} {rec['market_ticker']} side={rec['side']} "
                f"research_probability={pct} horizon={rec.get('horizon_s')}s")

    def deliver(self, rec: dict) -> dict:
        for k, v in REQUIRED.items():
            if rec.get(k) is not v:
                return {"status": "refused", "reason": f"flag {k}"}
        kind = rec.get("kind")
        if ROUTES.get(kind) != "research":
            return {"status": "refused", "reason": "unrouted_kind"}
        if kind in PREDICTIVE_KINDS and not self.predictive_enabled:
            return {"status": "suppressed", "reason": "validation_gate_closed"}
        now = self.clock()
        if now - rec["decision_t"] > MAX_AGE_S[kind]:
            return {"status": "suppressed", "reason": "stale"}
        key = self.key(rec)
        if key in self.delivered_keys:
            return {"status": "suppressed", "reason": "duplicate"}
        text = format_three_line(rec)
        try:
            self.transport.send(text)
        except RuntimeError as exc:
            return {"status": "failed", "reason": str(exc)}   # key NOT recorded: a retry may still deliver
        self.delivered_keys.add(key)
        latency = now - rec["decision_t"]
        self.latencies.append(latency)
        return {"status": "sent", "latency_s": latency}
