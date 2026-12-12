"""Save and reload registered checkpoints for the top-of-book DEVELOPMENT variant.

Each checkpoint stores the state dict, the training normalization (mu, sd), and a fingerprint of the training
inputs: SHA-256 of the dev bundle, the training configuration, the seed, and the torch version. A reference window
(the first test candidate) is predicted in the training run; after reload the same window must reproduce that
probability to 1e-6. Weights live in ~/.kalshi-research/checkpoints (not committed); the manifest is committed.
"""
from __future__ import annotations

import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_topbook_train as T  # noqa: E402
import research_road90_inference as I  # noqa: E402

CKPT_DIR = Path.home() / ".kalshi-research" / "checkpoints" / "road90_topbook_dev"
MANIFEST = HERE.parent / "research_artifacts" / "checkpoints" / "road90_topbook_dev_manifest.json"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fingerprint() -> dict:
    import torch
    return {"bundle_sha256": sha256_file(T.B.BUNDLE), "horizon_s": T.HORIZON, "target_c": T.TARGET,
            "window": T.W, "epochs": T.EPOCHS, "lr": T.LR, "batch": T.BATCH, "seed": T.SEED,
            "torch": torch.__version__, "side": "yes", "variant": "top_of_book_1level_padded_to_10"}


def train_and_save():
    import torch
    from sklearn.metrics import roc_auc_score
    CKPT_DIR.mkdir(parents=True, exist_ok=True)
    rows = T.B.bundle_candidates(T.B.BUNDLE, Counter())
    series = T.series_by_market(T.B.BUNDLE)
    X, y, keep = T.build(rows, series)
    markets = sorted({r["ticker"] for r in keep}, key=lambda t: next(r["open_time"] for r in keep if r["ticker"] == t))
    cut = int(len(markets) * 0.7)
    train_m = set(markets[:cut])
    tr = np.array([r["ticker"] in train_m for r in keep])
    Xtr, ytr, Xte, yte = X[tr], y[tr], X[~tr], y[~tr]
    ref = next(r for r, t in zip(keep, tr) if not t)
    ref_states = series[ref["ticker"]]
    mu = Xtr.reshape(-1, Xtr.shape[-1]).mean(0); sd = Xtr.reshape(-1, Xtr.shape[-1]).std(0) + 1e-6
    Xtr_n = (Xtr - mu) / sd
    fp = fingerprint()
    manifest = {"fingerprint": fp, "fingerprint_sha256": hashlib.sha256(json.dumps(fp, sort_keys=True).encode()).hexdigest(),
                "architectures": {}}
    from research_engine_c import build_models
    for name, ctor in build_models(T.W).items():
        torch.manual_seed(T.SEED)
        net = ctor()
        opt = torch.optim.Adam(net.parameters(), lr=T.LR)
        loss_fn = torch.nn.BCEWithLogitsLoss()
        Xt = torch.tensor(Xtr_n, dtype=torch.float32); yt = torch.tensor(ytr)
        for _ in range(T.EPOCHS):
            perm = torch.randperm(len(Xt)); net.train()
            for i in range(0, len(Xt), T.BATCH):
                idx = perm[i:i + T.BATCH]
                opt.zero_grad(); loss_fn(net(Xt[idx]), yt[idx]).backward(); opt.step()
        net.eval()
        path = CKPT_DIR / f"{name}.pt"
        torch.save({"state_dict": net.state_dict(), "mu": mu.astype(np.float32), "sd": sd.astype(np.float32),
                    "architecture": name, "fingerprint_sha256": manifest["fingerprint_sha256"]}, path)
        pred = I.Predictor(name, mu, sd, window=T.W)
        pred.net.load_state_dict(net.state_dict())
        ref_prob, _ = pred.predict(ref_states, ref["t"])
        manifest["architectures"][name] = {"file_sha256": sha256_file(path), "bytes": path.stat().st_size,
                                           "reference_prob": ref_prob, "reference_t": ref["t"], "reference_ticker": ref["ticker"]}
        print(name, manifest["architectures"][name]["reference_prob"], flush=True)
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def verify():
    import torch
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    rows = T.B.bundle_candidates(T.B.BUNDLE, Counter())
    series = T.series_by_market(T.B.BUNDLE)
    results = {}
    for name, meta in manifest["architectures"].items():
        path = CKPT_DIR / f"{name}.pt"
        if sha256_file(path) != meta["file_sha256"]:
            results[name] = "FILE_HASH_MISMATCH"; continue
        ck = torch.load(path, map_location="cpu", weights_only=False)
        if ck["fingerprint_sha256"] != manifest["fingerprint_sha256"]:
            results[name] = "FINGERPRINT_MISMATCH"; continue
        pred = I.Predictor(name, ck["mu"], ck["sd"], state_dict=ck["state_dict"], window=T.W)
        prob, _ = pred.predict(series[meta["reference_ticker"]], meta["reference_t"])
        ok = prob is not None and abs(prob - meta["reference_prob"]) <= 1e-6
        results[name] = "OK" if ok else f"MISMATCH reloaded={prob} saved={meta['reference_prob']}"
    return results


if __name__ == "__main__":
    if "--verify" in sys.argv:
        print(json.dumps(verify(), indent=2))
    else:
        m = train_and_save()
        print(json.dumps(m["fingerprint"], indent=2))
