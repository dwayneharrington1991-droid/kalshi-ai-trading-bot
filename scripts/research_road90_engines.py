"""Engine registry A–K with explicit abstention (R90-208). DEVELOPMENT ONLY.

Every engine letter has exactly one status. Nothing is silently absent:
  EMITTER        an emit() that returns an EngineOutput (possibly an explicit abstention)
  EMITTER_DICT   an emit that returns a plain dict, adapted to EngineOutput by the caller
  TRAINING_ONLY  training code with no forecasting emitter; it can never produce a forecast
  EMITTER_CLASS  a class whose emit() returns an EngineOutput; Engine J abstains (model_not_fitted) until fitted
  NOT_IMPLEMENTED no module exists; every request returns an explicit abstention
A registered engine with no fitted or registered model still abstains through its own emitter; this registry never
turns a missing model into a probability.
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_engine_interface as I  # noqa: E402

STATUS = {
    "A": ("EMITTER", "research_road90_engine_a"),
    "B": ("EMITTER", "research_road90_engine_b"),
    "C": ("TRAINING_ONLY", "research_road90_engine_c"),
    "D": ("EMITTER", "research_road90_engine_d"),
    "E": ("EMITTER", "research_road90_engine_e"),
    "F": ("EMITTER", "research_road90_engine_f"),
    "G": ("EMITTER", "research_road90_engine_g"),
    "H": ("EMITTER", "research_road90_engine_h"),
    "I": ("EMITTER", "research_road90_engine_i"),
    "J": ("EMITTER_CLASS", "research_road90_engine_j_pipeline"),
    "K": ("EMITTER_DICT", "research_road90_engine_k"),
}


def status(letter: str) -> str:
    if letter not in STATUS:
        raise I.InterfaceError(f"unknown engine {letter!r}")
    return STATUS[letter][0]


def abstain_not_implemented(letter: str, market_ticker: str, side: str, decision_t: float,
                            emitted_at: float) -> I.EngineOutput:
    return I.make(engine_id=letter, engine_version="unimplemented", model_digest=None, market_ticker=market_ticker,
                  side=side, decision_t=decision_t, emitted_at=emitted_at, input_receipts={},
                  probability=None, abstain=True, abstain_reason="engine_not_implemented")


def check_modules() -> dict:
    """Import every registered module. Returns {letter: 'ok' | error text}. Used by tests and the status check."""
    out = {}
    for letter, (kind, module) in STATUS.items():
        if module is None:
            out[letter] = "ok"
            continue
        try:
            importlib.import_module(module)
            out[letter] = "ok"
        except Exception as exc:  # noqa: BLE001 - report, never hide
            out[letter] = f"{type(exc).__name__}: {exc}"
    return out
