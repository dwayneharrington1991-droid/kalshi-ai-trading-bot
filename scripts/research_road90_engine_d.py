"""Engine D adapter: zero-shot Chronos-Bolt tiny emitted as EngineOutput (research only, uncalibrated).

Input: a context of Kalshi contract mids (one per second, ending at the decision). Chronos returns a quantile curve for
the mid `horizon` seconds ahead. P(mid rises) is derived by inverting that curve at the last observed mid and
clamping to the outer quantile levels (0.05 to 0.95). The result is a quantile-derived probability, NOT calibrated,
and the version string says so. Insufficient context abstains.

The model is loaded from the local Hugging Face cache offline; model_digest is the SHA-256 of its weights file.
"""
from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_engine_interface as I  # noqa: E402

os.environ.setdefault("HF_HUB_OFFLINE", "1")
MODEL_ID = "amazon/chronos-bolt-tiny"
CACHE = Path.home() / ".cache" / "huggingface" / "hub" / "models--amazon--chronos-bolt-tiny"
CONTEXT_S = 300
HORIZON_S = 64  # Chronos-Bolt native trained horizon (config prediction_length 64). 180 s was an unvalidated extrapolation; longer horizons go to Chronos-2 (approved 90155).
LEVELS = [round(0.05 * k, 2) for k in range(1, 20)]  # 0.05 .. 0.95
VERSION = "chronos-bolt-tiny-zeroshot/quantile-derived-uncalibrated"


def weights_digest() -> str:
    snap = next((CACHE / "snapshots").iterdir())
    return hashlib.sha256((snap / "model.safetensors").read_bytes()).hexdigest()


def load_pipeline():
    from chronos import BaseChronosPipeline
    return BaseChronosPipeline.from_pretrained(MODEL_ID, device_map="cpu")


def prob_up(pipe, mids: list) -> float:
    import numpy as np
    import torch
    ctx = torch.tensor(np.asarray(mids[-CONTEXT_S:], dtype=np.float32))[None]
    q, _ = pipe.predict_quantiles(ctx, prediction_length=HORIZON_S, quantile_levels=LEVELS)
    curve = q[0, -1, :].detach().numpy().astype(float)  # quantile values at the horizon, increasing in level
    last = float(mids[-1])
    if last <= curve[0]:
        p_above = 1 - LEVELS[0]
    elif last >= curve[-1]:
        p_above = 1 - LEVELS[-1]
    else:
        import numpy as np
        p_below = float(np.interp(last, curve, LEVELS))
        p_above = 1 - p_below
    return min(max(p_above, 0.05), 0.95)


def emit(pipe, mids: list, market_ticker: str, side: str, decision_t: float, emitted_at: float,
         newest_mid_t: float, digest: str) -> I.EngineOutput:
    common = dict(engine_id="D", engine_version=VERSION, model_digest=digest, market_ticker=market_ticker, side=side,
                  decision_t=decision_t, emitted_at=emitted_at, input_receipts={"kalshi_mid": newest_mid_t},
                  horizon_s=HORIZON_S)
    if len(mids) < CONTEXT_S:
        return I.make(**common, probability=None, abstain=True, abstain_reason="insufficient_context")
    return I.make(**common, probability=prob_up(pipe, mids))
