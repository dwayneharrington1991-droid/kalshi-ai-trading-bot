"""Neural engine outputs as a shadow-logger engine function (R90-209). DEVELOPMENT ONLY, research only.

run_shadow(ticks, {"neural": make_tick_fn(...)}, log) writes each tick's per-architecture EngineOutput records to the
shadow log. The runner is injected, so tests need no checkpoints. Each call re-reads the given recordings up to the
tick's decision time (causal, replay only), so it is slow on long recordings; that is stated, not hidden.
Outputs are research predictions of development top-of-book checkpoints: no skill is claimed, no alert or order exists.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_inference_runner as INR  # noqa: E402


def make_tick_fn(paths, ticker: str, runner=INR.run):
    paths = list(paths)

    def fn(tick: dict) -> list:
        rec = runner(paths, ticker, float(tick["t"]))
        if rec.get("research_only") is not True or rec.get("alert") is not False or rec.get("order") is not False:
            raise ValueError("neural runner record lacks research-only flags")
        return rec["outputs"]

    return fn
