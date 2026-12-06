"""Synthetic Linux memory probe that calls the pinned Engine C comparison unmodified."""
import argparse
import gc
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import numpy as np

REGISTERED = "38ae6750a590ac5c7002bb9af42848f1cec0bb69"


def memory():
    return {row.split(":")[0]: int(row.split()[1])
            for row in Path("/proc/self/status").read_text().splitlines()
            if row.startswith(("VmRSS:", "VmHWM:"))}


def probe(compare, fit_size, cal_size, architecture=None):
    stage = ["fixture"]
    peaks = {}
    stop = threading.Event()

    def sample():
        while not stop.wait(.1):
            group = stage[0]
            peaks[group] = max(peaks.get(group, 0), memory()["VmRSS"])

    def emit(event, **extra):
        print(json.dumps({"event": event, "monotonic_time": time.monotonic(), **memory(), **extra}), flush=True)

    threading.Thread(target=sample, daemon=True).start()
    rng = np.random.default_rng(964)
    meta = {"window": 100, "delay": 5, "horizon": 120, "venue": "coinbase"}

    def example(n, prefix):
        raw = rng.standard_normal((n, 100, 10, 5), dtype=np.float32)
        for channel in (1, 3):
            np.abs(raw[..., channel], out=raw[..., channel])
        return meta, raw, rng.uniform(.2, .65, n), np.arange(n) % 2 == 0, {f"{prefix}{i}" for i in range(n)}

    original_train = compare.train_eval
    original_build = compare.build_models

    def measured(name, *args, **kwargs):
        emit("before_model", architecture=name, preceding_phase=stage[0], preceding_peak_kib=peaks.get(stage[0]))
        stage[0] = name
        start = time.monotonic()
        try:
            return original_train(name, *args, **kwargs)
        finally:
            emit("model_returned", architecture=name, seconds=time.monotonic() - start, phase_peak_kib=peaks.get(name))
            gc.collect()
            emit("after_gc", architecture=name)

    if architecture:
        # Isolate one registered architecture in this child process without
        # changing its optimizer, labels, arrays, batch order, or epoch count.
        compare.build_models = lambda width: {architecture: original_build(width)[architecture]}
    compare.train_eval = measured
    try:
        emit("starting", fit=fit_size, calibration=cal_size)
        fit, cal = example(fit_size, "FIT"), example(cal_size, "CAL")
        emit("fixture_ready", phase_peak_kib=peaks.get(stage[0]))
        stage[0] = "feature_and_baseline"
        result = compare.compare(fit, cal)
        emit("completed", phase_peaks_kib=peaks, result=result)
    finally:
        compare.train_eval, compare.build_models = original_train, original_build
        stop.set()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--checkout", required=True, type=Path)
    ap.add_argument("--fit", type=int, default=6000)
    ap.add_argument("--calibration", type=int, default=5000)
    ap.add_argument("--architecture")
    args = ap.parse_args()
    try:
        if os.environ.get("SLEDGEHAMMER_OFFBOX_WORKER") != "1" or Path("/home/opc/dual-ai-alerts").exists():
            raise ValueError("synthetic probe requires an acknowledged off-box Linux worker")
        if not 30 <= args.fit <= 6000 or not 30 <= args.calibration <= 5000:
            raise ValueError("synthetic fixture exceeds resource probe bounds")
        git = lambda *command: subprocess.check_output(["git", *command], cwd=args.checkout, text=True, timeout=10).strip()
        if git("rev-parse", "HEAD") != REGISTERED or git("status", "--porcelain"):
            raise ValueError("detached registered checkout and clean tree are required")
        sys.path.insert(0, str((args.checkout / "scripts").resolve()))
        import research_engine_c_executable as exact
        if not Path(exact.__file__).resolve().is_relative_to(args.checkout.resolve()):
            raise ValueError("benchmark did not load registered code")
        from research_engine_c_streamed import preflight
        preflight()
        probe(exact, args.fit, args.calibration, args.architecture)
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
