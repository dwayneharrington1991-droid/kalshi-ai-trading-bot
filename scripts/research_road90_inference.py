"""Inference-ready component: decision-time features only.

predict(states, decision_t) builds the 100 x 10 x 5 window with research_road90_tensor.window_at, which uses only
states received at or before each grid second ending at decision_t, then normalizes with fixed training statistics
and runs one architecture. Any state received after decision_t is ignored by construction; a test checks this.

This component does not carry trained weights. The training runs in this repository did not save checkpoints.
Weights, normalization and calibration must be supplied from a registered training run before any output is used.
Outputs are research diagnostics, never orders or alerts.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_tensor as tz  # noqa: E402
import research_engine_c as E  # noqa: E402

ARCHITECTURES = ("deeplob_lite", "tlob_lite", "causal_tcn", "lit_lite", "lobert_lite", "gated_gru", "causal_attn")


class Predictor:
    def __init__(self, architecture: str, mu: np.ndarray, sd: np.ndarray, state_dict=None, window: int = 100):
        import torch
        if architecture not in ARCHITECTURES:
            raise ValueError(f"unknown architecture {architecture!r}")
        self.name = architecture
        self.W = window
        self.mu = np.asarray(mu, dtype=np.float32)
        self.sd = np.asarray(sd, dtype=np.float32)
        self.net = E.build_models(window)[architecture]()
        if state_dict is not None:
            self.net.load_state_dict(state_dict)
        self.net.eval()
        self.torch = torch

    def predict(self, states, decision_t: float):
        """states: list of (received_epoch, levels (10,4)) sorted by time. Returns (probability, audit)."""
        x, audit = tz.window_at(states, decision_t, W=self.W)
        if x is None:
            return None, audit
        x = (x - self.mu) / self.sd
        with self.torch.no_grad():
            logit = self.net(self.torch.tensor(x[None], dtype=self.torch.float32)).item()
        return 1.0 / (1.0 + float(np.exp(-logit))), {"reason": "ok", "name": self.name}
