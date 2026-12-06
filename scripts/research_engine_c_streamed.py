"""Off-box Engine C comparison using bounded batches and checksum-verified mapped tensors."""
import argparse
from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import zipfile

import numpy as np

from research_engine_c import N_LEVELS, build_models, hand_features
from research_engine_c_executable import MIN_MARKETS, metrics
from research_sledgehammer_cohort import pinned_json, protocol_digest, registry, utc_now

BATCH = 128
EVAL_BATCH = 256
MAX_MEMBER_BYTES = 768 * 1024 ** 2
KEYS = ("metadata", "t", "ticker", "side", "sequence", "bid", "future_bid", "bid_rise")


def protocol_sha256():
    return protocol_digest(Path(__file__).name, "research_engine_c.py", "research_engine_c_executable.py",
                           "research_engine_c_examples.py", "research_sledgehammer_cohort.py")


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def slices(length, width=BATCH):
    return (slice(i, i + width) for i in range(0, length, width))


def mapped(path, digest, directory, plan, phase, cleanup):
    if path.is_symlink() or sha(path) != digest:
        raise ValueError("example archive checksum or path mismatch")
    with zipfile.ZipFile(path) as z:
        files = z.infolist()
        allowed = {name + ".npy" for name in KEYS} | {"adverse.npy"}
        if (not {name + ".npy" for name in KEYS} <= {f.filename for f in files}
                or len({f.filename for f in files}) != len(files)
                or any(f.filename not in allowed or f.file_size > MAX_MEMBER_BYTES for f in files)):
            raise ValueError("invalid tensor archive layout or size")
        if shutil.disk_usage(directory).free < sum(f.file_size for f in files) + 512 * 1024 ** 2:
            raise ValueError("insufficient disk for mapped tensor workspace")
        loaded = {}
        for f in files:
            if f.filename == "adverse.npy":
                continue
            name = f.filename[:-4]
            target = directory / f.filename
            with z.open(f) as source, target.open("xb") as out:
                shutil.copyfileobj(source, out, length=1024 ** 2)
            loaded[name] = np.load(target, mmap_mode="r", allow_pickle=False)
            cleanup.callback(loaded[name]._mmap.close)
    meta = json.loads(loaded["metadata"].item())
    lo, hi = plan.spans[phase]
    if meta["schema"] != "engine-c-executable.v1" or meta["registry_sha256"] != plan.digest or meta["phase"] != phase:
        raise ValueError("wrong tensor cohort")
    X, times, tickers, side, bid, future, y = (loaded[k] for k in ("sequence", "t", "ticker", "side", "bid", "future_bid", "bid_rise"))
    n, window = len(times), meta["window"]
    if (type(window) is not int or not 20 <= window <= 300 or window % 10 or X.shape != (n, window, N_LEVELS, 5)
            or X.dtype != np.float32 or not all(arr.ndim == 1 and len(arr) == n for arr in (times, tickers, side, bid, future, y))
            or not np.all((lo <= times) & (times < hi)) or not np.isin(side, ["UP", "DOWN"]).all()
            or not np.all((0 < bid) & (bid < 1) & (0 < future) & (future < 1))
            or not np.array_equal(y, future > bid) or len(set(zip(tickers, times))) != n):
        raise ValueError("invalid causal tensor metadata or labels")
    for batch in slices(n):
        if not np.isfinite(X[batch]).all():
            raise ValueError("nonfinite tensor values")
    if len(set(tickers)) < MIN_MARKETS:
        raise ValueError("insufficient distinct market support")
    return meta, X, bid, y, set(tickers)


@contextmanager
def cohort(path, digest, plan, phase, scratch):
    with tempfile.TemporaryDirectory(prefix=f"enginec-{phase}-", dir=scratch) as tmp, ExitStack() as cleanup:
        yield mapped(path, digest, Path(tmp), plan, phase, cleanup)


def moments(X):
    count = int(np.prod(X.shape[:-1]))
    center = sum(X[s].sum(axis=(0, 1, 2), dtype=np.float64) for s in slices(len(X))) / count
    squared = sum(np.square(X[s] - center).sum(axis=(0, 1, 2)) for s in slices(len(X)))
    return center.astype(np.float32), (np.sqrt(squared / count) + 1e-6).astype(np.float32)


def train_eval(name, Xtr, ytr, Xva, center, scale, *, epochs=8, seed=0, state_out=None):
    import torch
    from torch import nn

    torch.manual_seed(seed)
    torch.set_num_threads(1)
    model = build_models(Xtr.shape[1])[name]()
    optimizer = torch.optim.AdamW(model.parameters(), lr=.001, weight_decay=.001)
    loss = nn.BCEWithLogitsLoss()
    for _ in range(epochs):
        model.train()
        perm = torch.randperm(len(Xtr)).numpy()
        for batch in slices(len(perm)):
            ix = perm[batch]
            x = torch.from_numpy((Xtr[ix] - center) / scale)
            target = torch.from_numpy(np.asarray(ytr[ix], dtype=np.float32))
            optimizer.zero_grad()
            loss(model(x), target).backward()
            optimizer.step()
    model.eval()
    forecast = np.empty(len(Xva), dtype=np.float32)
    with torch.no_grad():
        for batch in slices(len(Xva), EVAL_BATCH):
            x = torch.from_numpy((Xva[batch] - center) / scale)
            forecast[batch] = torch.sigmoid(model(x)).numpy()
    if state_out is not None:
        with state_out.open("xb") as stream:
            np.savez_compressed(stream, center=center, scale=scale, window=Xtr.shape[1],
                                **{f"weight.{key}": value.numpy() for key, value in model.state_dict().items()})
            stream.flush()
            os.fsync(stream.fileno())
    return forecast, sum(param.numel() for param in model.parameters())


def predict_saved(name, path, digest, X):
    import torch

    if sha(path) != digest:
        raise ValueError("saved weights checksum mismatch")
    with np.load(path, allow_pickle=False) as artifact:
        window = int(artifact["window"].item())
        if X.ndim != 4 or X.shape[1:] != (window, N_LEVELS, 5):
            raise ValueError("saved model tensor shape mismatch")
        center, scale = artifact["center"], artifact["scale"]
        model = build_models(window)[name]().eval()
        expected = model.state_dict()
        if (set(artifact.files) != {"center", "scale", "window", *(f"weight.{key}" for key in expected)}
                or center.shape != (5,) or scale.shape != (5,) or not np.isfinite(center).all()
                or not np.isfinite(scale).all() or np.any(scale <= 0)):
            raise ValueError("invalid saved normalization or model layout")
        weights = {}
        for key, tensor in expected.items():
            value = artifact[f"weight.{key}"]
            if tuple(value.shape) != tuple(tensor.shape) or not np.isfinite(value).all():
                raise ValueError("invalid saved weight")
            weights[key] = torch.from_numpy(value)
        model.load_state_dict(weights, strict=True)
    result = np.empty(len(X), dtype=np.float32)
    with torch.no_grad():
        for batch in slices(len(X), EVAL_BATCH):
            if not np.isfinite(X[batch]).all():
                raise ValueError("invalid inference tensor")
            result[batch] = torch.sigmoid(model(torch.from_numpy((X[batch] - center) / scale))).numpy()
    return result


def baselines(fit, cal):
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    reports = {"fit_rate": metrics(np.full(len(cal[3]), fit[3].mean()), cal[3])}
    for name, depth in (("quote_logistic", False), ("depth_logistic", True)):
        def matrix(data):
            result = data[2][:, None]
            return np.column_stack((result, [hand_features(x) for x in data[1]])) if depth else result
        clf = make_pipeline(StandardScaler(), LogisticRegression()).fit(matrix(fit), fit[3])
        reports[name] = metrics(clf.predict_proba(matrix(cal))[:, 1], cal[3])
    return reports


def compare(fit, cal, checkpoint, identity):
    import torch

    keys = ("window", "delay", "horizon", "venue")
    if fit[4] & cal[4] or any(fit[0][key] != cal[0][key] for key in keys) or len(set(fit[3])) != 2:
        raise ValueError("incompatible fit and calibration packets")
    if (not checkpoint.is_dir() or checkpoint.is_symlink()
            or (os.name != "nt" and checkpoint.stat().st_mode & 0o077)):
        raise ValueError("checkpoint directory must already exist and be private")
    identity = {**identity, "torch": torch.__version__, "numpy": np.__version__}
    rates = baselines(fit, cal)
    center, scale = moments(fit[1])
    for model in build_models(fit[1].shape[1]):
        path = checkpoint / f"{model}.json"
        weights = checkpoint / f"{model}.npz"
        if path.is_file():
            record = json.loads(path.read_text())
            if (record["identity"] != identity or record["model"] != model or not weights.is_file()
                    or record.get("weights_sha256") != sha(weights)):
                raise ValueError("checkpoint belongs to another cohort or runtime")
            rates[model] = record["metrics"]
            continue
        with tempfile.TemporaryDirectory(prefix=f".{model}-", dir=checkpoint) as temp:
            state = Path(temp) / "weights.npz"
            predictions, size = train_eval(model, fit[1], fit[3], cal[1], center, scale, state_out=state)
            state_sha = sha(state)
            np.testing.assert_allclose(predictions, predict_saved(model, state, state_sha, cal[1]), atol=1e-6, rtol=1e-5)
            result = {**metrics(predictions, cal[3]), "parameters": size}
            raw = json.dumps({"identity": identity, "model": model, "metrics": result,
                              "weights_sha256": state_sha}, sort_keys=True, allow_nan=False)
            receipt = Path(temp) / "receipt.json"
            with receipt.open("w") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(state, weights)
            os.replace(receipt, path)
        rates[model] = result
    return {"status": "DEVELOPMENT_CALIBRATION_DIAGNOSTIC", "fit_markets": len(fit[4]),
            "calibration_markets": len(cal[4]), "models": rates}


def preflight():
    if os.environ.get("SLEDGEHAMMER_OFFBOX_WORKER") != "1" or Path("/home/opc/dual-ai-alerts").exists():
        raise ValueError("Engine C may run only on an acknowledged off-box worker")
    if os.name == "nt":
        import ctypes

        class MemoryStatus(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                (name, ctypes.c_ulonglong) for name in ("total", "available", "total_page", "available_page",
                                                        "total_virtual", "available_virtual", "extended_virtual")
            ]

        status = MemoryStatus()
        status.length = ctypes.sizeof(status)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            raise ValueError("desktop memory could not be verified")
        available = status.available
    else:
        from research_registered_runner import available_memory
        available = available_memory()
    if available < 2 * 1024 ** 3:
        raise ValueError("less than 2 GiB available memory on the off-box worker")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for field in ("registry", "fit", "calibration"):
        ap.add_argument(f"--{field}", type=Path, required=True)
        ap.add_argument(f"--{field}-sha256", required=True)
    ap.add_argument("--scratch", type=Path, required=True)
    ap.add_argument("--checkpoint", type=Path, required=True)
    args = ap.parse_args()
    try:
        plan = registry(args.registry, args.registry_sha256)
        protocol = protocol_sha256()
        if pinned_json(args.registry, plan.digest).get("engine_c_streamed_protocol_sha256") != protocol:
            raise ValueError("new Engine C method needs a separate registration")
        if not max(plan.frozen, plan.spans["calibration"][1]) <= utc_now() < plan.spans["prospective"][0]:
            raise ValueError("outside the registered development period")
        preflight()
        identity = {"registry": plan.digest, "protocol": protocol, "fit": args.fit_sha256,
                    "calibration": args.calibration_sha256}
        with cohort(args.fit, args.fit_sha256, plan, "fit", args.scratch) as fit, cohort(
            args.calibration, args.calibration_sha256, plan, "calibration", args.scratch
        ) as cal:
            report = compare(fit, cal, args.checkpoint, identity)
        print(json.dumps(report, allow_nan=False))
    except (OSError, ValueError, TypeError, KeyError, AssertionError, zipfile.BadZipFile) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
