"""Training orchestration (R90-119). DEVELOPMENT ONLY. Eligibility gate, seeds, atomic checkpoints. No real fitting here.

- train_gate(path, protected): refuses to train on any file that fails research_road90_eligibility.check_file.
  Empty protected list is treated as UNKNOWN, not as safe, so it refuses.
- run_training(fit_fn, files, protected, seed, ckpt_dir): fits only on gated files, seeds numpy and random,
  writes a checkpoint atomically (temp file, fsync, os.replace) with a sha256 digest and the seed and file list.
- Real fitting on real recordings is AWAITING DATA (no eligible files exist); tests use synthetic fixtures only.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
from pathlib import Path

import numpy as np

import research_road90_eligibility as E


class TrainingRefused(RuntimeError):
    pass


def train_gate(path: Path, protected: list) -> None:
    if not protected:
        raise TrainingRefused("protected-window list is empty or unknown; refusing to train")
    res = E.check_file(Path(path), protected)
    if not res.get("eligible"):
        raise TrainingRefused(f"not eligible: {res.get('reason', 'unknown')}")


def _atomic_json(path: Path, obj: dict) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    data = json.dumps(obj, sort_keys=True, indent=1).encode("utf-8")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    return hashlib.sha256(data).hexdigest()


def run_training(fit_fn, files: list, protected: list, seed: int, ckpt_dir: Path) -> dict:
    for f in files:
        train_gate(Path(f), protected)  # any refusal aborts the whole run before any fit
    random.seed(seed)
    np.random.seed(seed)
    model = fit_fn(seed=seed, files=[str(f) for f in files])
    ckpt = {"seed": seed, "files": [str(f) for f in files], "model_repr": repr(model)[:200]}
    digest = _atomic_json(Path(ckpt_dir) / f"checkpoint_seed{seed}.json", ckpt)
    return {"status": "fitted", "seed": seed, "checkpoint_sha256": digest, "model": model}
