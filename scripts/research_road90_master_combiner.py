"""MASTER causal combiner (research only).

Combines engine EngineOutputs for ONE market, ONE side and ONE horizon at ONE decision time. Rules:
  - Causal: every input must have been received at or before decision_t; a later receipt raises (lookahead).
  - Matched: all inputs must share market, side and horizon. Probabilities for different outcomes or horizons are never
    averaged; a mismatch raises.
  - Stale: an input older than MAX_AGE_S at decision_t is dropped (not used), never extrapolated.
  - Disagreement: if the fresh probabilities span more than MAX_SPREAD, the combiner abstains (engines_disagree).
  - Coverage: fewer than MIN_INPUTS fresh inputs -> abstain (insufficient_fresh_inputs).
  - Weighting: weights are FIXED parameters supplied by the caller (fitted only on data that precedes the scored
    period). The combiner never fits weights itself, so it cannot tune on the outcomes it is scored on.
Output: an EngineOutput with engine_id "MASTER", model_digest = SHA-256 of the combiner parameters, and input_receipts
listing every input that was used.
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_engine_interface as I  # noqa: E402

MAX_AGE_S = 2.0
MAX_SPREAD = 0.25
MIN_INPUTS = 2
EPS = 1e-6
VERSION = "master-causal-combiner/2"


def params_digest(weights: dict, outcome_bindings: dict | None = None) -> str:
    blob = {"version": VERSION, "max_age_s": MAX_AGE_S, "max_spread": MAX_SPREAD, "min_inputs": MIN_INPUTS,
            "weights": {k: float(v) for k, v in sorted(weights.items())}, "outcome_bindings": outcome_bindings or {}}
    return hashlib.sha256(json.dumps(blob, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _logit(p: float) -> float:
    p = min(1 - EPS, max(EPS, p))
    return math.log(p / (1 - p))


def combine(outputs: list, decision_t: float, weights: dict, emitted_at: float, *,
            outcome_bindings: dict | None = None) -> I.EngineOutput:
    if not outputs:
        raise I.InterfaceError("no inputs")
    if not all(math.isfinite(v) and v >= 0 for v in weights.values()) or not math.isfinite(emitted_at):
        raise I.InterfaceError("invalid engine weights or emission time")
    if len({o.engine_id for o in outputs}) != len(outputs):
        raise I.InterfaceError("duplicate engine input")
    bindings = outcome_bindings or {}
    if any(not isinstance(value, (tuple, list)) or len(value) != 3 or
           any(not isinstance(x, str) or not x for x in value) for value in bindings.values()):
        raise I.InterfaceError("invalid outcome binding")
    market, side, horizon = outputs[0].market_ticker, outputs[0].side, outputs[0].horizon_s
    for o in outputs:
        o.validate()
        if not math.isfinite(o.emitted_at) or o.emitted_at > emitted_at:
            raise I.InterfaceError("input engine output not available at MASTER emission")
        if (o.market_ticker, o.side, o.horizon_s) != (market, side, horizon):
            raise I.InterfaceError("mixed market, side or horizon: refusing to combine unmatched outcomes")
        if o.decision_t != decision_t:
            raise I.InterfaceError("inputs at different decision times")
        for name, rt in o.input_receipts.items():
            if not math.isfinite(rt) or rt > decision_t:
                raise I.InterfaceError(f"lookahead: input {o.engine_id}.{name} received after decision_t")
    fresh = []
    outcomes = set()
    unbound = False
    for o in outputs:
        if o.abstain or o.probability is None:
            continue
        if o.engine_id not in weights or weights[o.engine_id] <= 0:
            continue
        binding = bindings.get(o.engine_id)
        if not binding or tuple(binding[:2]) != (o.engine_version, o.model_digest):
            unbound = True
            continue
        if not o.input_receipts:
            continue
        age = decision_t - min(o.input_receipts.values())
        if age > MAX_AGE_S:
            continue
        fresh.append(o)
        outcomes.add(binding[2])
    if len(outcomes) > 1:
        raise I.InterfaceError("mixed target outcomes: refusing to combine")
    receipts = {f"{o.engine_id}.{k}": v for o in fresh for k, v in o.input_receipts.items()}
    common = dict(engine_id="MASTER", engine_version=VERSION, model_digest=params_digest(weights, bindings),
                  market_ticker=market, side=side, decision_t=decision_t, emitted_at=emitted_at,
                  input_receipts=receipts, horizon_s=horizon)
    if len(fresh) < MIN_INPUTS:
        reason = "unbound_outcomes" if unbound else "insufficient_fresh_inputs"
        return I.make(**common, probability=None, abstain=True, abstain_reason=reason)
    probs = [o.probability for o in fresh]
    if max(probs) - min(probs) > MAX_SPREAD:
        return I.make(**common, probability=None, abstain=True, abstain_reason="engines_disagree")
    wsum = sum(weights[o.engine_id] for o in fresh)
    z = sum(weights[o.engine_id] * _logit(o.probability) for o in fresh) / wsum
    return I.make(**common, probability=1 / (1 + math.exp(-z)))
