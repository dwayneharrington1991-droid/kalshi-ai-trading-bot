"""Uniform CPU adapters for time-series foundation models (research only; never imported by production services).

forecast(name, contexts, horizon) -> array (batch, horizon, 3) with quantiles q10, q50, q90.
Each model is loaded lazily, once per process; callers run one model per process to bound memory.
"""
import os

import numpy as np

os.environ.setdefault("TIREX_NO_CUDA", "1")
MODELS = {
    "chronos_bolt_tiny": "amazon/chronos-bolt-tiny",
    "chronos_bolt_small": "amazon/chronos-bolt-small",
    "chronos2": "amazon/chronos-2",
    "tirex": "NX-AI/TiRex",
    "timesfm25": "google/timesfm-2.5-200m-pytorch",
}
Q = [0.1, 0.5, 0.9]
_loaded = {}


def _load(name):
    if name in _loaded:
        return _loaded[name]
    import torch
    torch.set_num_threads(max(1, (os.cpu_count() or 2) // 2))   # leave half the cores for the rest of the machine
    if name.startswith("chronos"):
        from chronos import BaseChronosPipeline
        m = BaseChronosPipeline.from_pretrained(MODELS[name], device_map="cpu")
    elif name == "tirex":
        from tirex import load_model
        m = load_model(MODELS[name], device="cpu")
    elif name == "timesfm25":
        import timesfm
        m = timesfm.TimesFM_2p5_200M_torch.from_pretrained(MODELS[name])
        m.compile(timesfm.ForecastConfig(max_context=512, max_horizon=128, normalize_inputs=True,
                                         use_continuous_quantile_head=True, fix_quantile_crossing=True))
    else:
        raise KeyError(name)
    _loaded[name] = m
    return m


def _padded(chunk):
    """Left-pad variable-length series with NaN (Chronos-Bolt and TiRex treat NaN as missing)."""
    n = max(len(c) for c in chunk)
    return np.stack([np.concatenate([np.full(n - len(c), np.nan, np.float32), c]) for c in chunk])


def forecast(name, contexts, horizon, batch=32):
    import torch
    m = _load(name)
    out = []
    for i in range(0, len(contexts), batch):
        chunk = [np.asarray(c, dtype=np.float32) for c in contexts[i:i + batch]]
        with torch.no_grad():
            if name.startswith("chronos_bolt"):
                q, _ = m.predict_quantiles(torch.tensor(_padded(chunk)), prediction_length=horizon, quantile_levels=Q)
                out.append(q.numpy())
            elif name == "chronos2":
                qs, _ = m.predict_quantiles([torch.tensor(c) for c in chunk], prediction_length=horizon,
                                            quantile_levels=Q)
                out.append(np.stack([np.asarray(x)[0] for x in qs]))       # (variates=1, horizon, q) per series
            elif name == "tirex":
                q, _ = m.forecast(context=torch.tensor(_padded(chunk)), prediction_length=horizon)
                q = np.asarray(q)                                          # levels 0.1 .. 0.9
                out.append(q[:, :, [0, 4, 8]])
            elif name == "timesfm25":
                _, q = m.forecast(horizon=horizon, inputs=chunk)
                q = np.asarray(q)                                          # mean, then deciles 0.1 .. 0.9
                out.append(q[:, :horizon, [1, 5, 9]])
    return np.concatenate(out, axis=0)
