"""Engine C adapter: saved top-of-book development checkpoints emitted as EngineOutput (research only).

Each architecture's probability comes from research_road90_inference.Predictor on a decision-time window built from
states received at or before the decision. The checkpoint file SHA-256 (from the committed manifest) is the
model_digest, and the training fingerprint is part of the engine version. Stale or incomplete windows abstain with
the reason the window builder reports.

Scope, stated in every output's version string: these are the top-of-book DEVELOPMENT variants (one real level padded
to the architectures' ten). They are not the 10-level depth models, and they carry no evidence of skill.
"""
from __future__ import annotations

import bisect
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_engine_interface as I  # noqa: E402
import research_road90_inference as INF  # noqa: E402
import research_road90_tensor as tz  # noqa: E402

CKPT_DIR = Path.home() / ".kalshi-research" / "checkpoints" / "road90_topbook_dev"
MANIFEST = HERE.parent / "research_artifacts" / "checkpoints" / "road90_topbook_dev_manifest.json"
HORIZON_S = 180
SCOPE = "topbook-dev-1level-padded"
WINDOW = 100  # must equal the training window (research_road90_topbook_train.W)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_manifest() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def load_predictor(name: str, manifest: dict | None = None):
    import torch
    manifest = manifest or load_manifest()
    meta = manifest["architectures"][name]
    path = CKPT_DIR / f"{name}.pt"
    if _sha(path) != meta["file_sha256"]:
        raise I.InterfaceError(f"checkpoint file for {name} does not match the manifest digest")
    ck = torch.load(path, map_location="cpu", weights_only=False)
    if ck["fingerprint_sha256"] != manifest["fingerprint_sha256"]:
        raise I.InterfaceError(f"checkpoint fingerprint for {name} does not match the manifest")
    pred = INF.Predictor(name, ck["mu"], ck["sd"], state_dict=ck["state_dict"], window=WINDOW)
    return pred, meta, manifest["fingerprint_sha256"]


def emit(pred, meta, fingerprint: str, states, market_ticker: str, side: str, decision_t: float, emitted_at: float):
    times = [s[0] for s in states]
    i = bisect.bisect_right(times, decision_t) - 1
    newest = times[i] if i >= 0 else decision_t
    version = f"{SCOPE}/{pred.name}/fp-{fingerprint[:12]}"
    prob, audit = pred.predict(states, decision_t)
    common = dict(engine_id="C", engine_version=version, model_digest=meta["file_sha256"], market_ticker=market_ticker,
                  side=side, decision_t=decision_t, emitted_at=emitted_at,
                  input_receipts={"book_state": newest}, horizon_s=HORIZON_S)
    if prob is None:
        return I.make(**common, probability=None, abstain=True, abstain_reason=audit.get("reason", "window_unavailable"))
    return I.make(**common, probability=prob)
