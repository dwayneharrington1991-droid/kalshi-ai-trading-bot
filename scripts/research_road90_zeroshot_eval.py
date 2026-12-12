"""Zero-shot forecaster evaluation on protected recordings, REPORTING ONLY (command 90212).
Follows docs/ROAD90_ZEROSHOT_PREREG.md. No training, calibration, tuning or selection. Results stay local.
"""
from __future__ import annotations

import json
import math
import random
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_book as BK  # noqa: E402
import research_road90_feed_driver as FD  # noqa: E402
import research_road90_price_dev_run as DR  # noqa: E402

SEED = 212
N_DECISIONS = 400
CONTEXT = 256
FUTURE = 120
SPACING = 60
MODELS = {"tirex": 64, "timesfm": 128, "chronos2": 1024, "chronos_bolt": 64}
HORIZONS = (5, 10, 15, 20, 30, 45, 60, 120)
OUT = Path.home() / ".kalshi-research" / "zeroshot"


class GridSpy:
    """Builds a causal 1-second YES mid grid per market. Records only; never emits anything."""
    def __init__(self):
        self.grid: dict = {}

    def on_tick(self, tk, t, b, a):
        g = self.grid.setdefault(tk, {})
        s = int(t)
        if s not in g:
            g[s] = (b + a) / 2.0


def forward_fill(raw: dict) -> dict:
    """Expand observed seconds to a full 1-second grid: each second carries the last observed mid (causal)."""
    out = {}
    for tk, g in raw.items():
        if not g:
            continue
        secs = sorted(g)
        full, last = {}, None
        for s in range(secs[0], secs[-1] + 1):
            if s in g:
                last = g[s]
            full[s] = last
        out[tk] = full
    return out


def build_grid(files) -> dict:
    spy, books = GridSpy(), {}
    for f in files:
        FD.drive_records(BK.iter_records(f), spy, books, emit_from=float("-inf"))
    return forward_fill(spy.grid)


def wilson(k: int, n: int):
    if n == 0:
        return None
    z = 1.96
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(c - h, 4), round(c + h, 4)]


def sample_decisions(grid: dict) -> list:
    cands = []
    for tk, g in grid.items():
        if len(g) < CONTEXT + FUTURE:
            continue
        secs = sorted(g)
        lo, hi = secs[0] + CONTEXT, secs[-1] - FUTURE
        for t in range(lo, hi + 1, SPACING):
            # full causal context (CONTEXT seconds before t, plus t) and the full future window must be present
            if all((t - k) in g for k in range(0, CONTEXT + 1)) and all((t + k) in g for k in range(1, FUTURE + 1)):
                cands.append((tk, t))
    rng = random.Random(SEED)
    rng.shuffle(cands)
    return cands[:N_DECISIONS]


def run(files=None, n_limit=None) -> dict:
    files = files or sorted((Path.home() / ".kalshi-research" / "recordings").glob("ws_*"),
                            key=lambda p: int(p.name.split("_")[1].split(".")[0]))
    t0 = time.time()
    grid = build_grid(files)
    decisions = sample_decisions(grid)
    if n_limit:
        decisions = decisions[:n_limit]
    fns = {}
    for name in MODELS:
        fns[name], _ = DR.load_forecaster(name)
    stats = {m: {h: {"dir_n": 0, "dir_k": 0, "mom_k": 0, "mae_f": [], "mae_p": [], "maxerr": []}
                 for h in HORIZONS if h <= MODELS[m]} for m in MODELS}
    for tk, t in decisions:
        g = grid[tk]
        ctx = [g[t - k] for k in range(CONTEXT, 0, -1)]
        mid_t = g[t]
        mom = g[t] - g[t - 5] if (t - 5) in g else 0.0
        for m in MODELS:
            steps = max(h for h in HORIZONS if h <= MODELS[m])
            out = fns[m](ctx, steps)
            if out.get("abstain"):
                continue
            med = out["median"]
            for h in stats[m]:
                if h - 1 >= len(med) or (t + h) not in g:
                    continue
                actual = g[t + h] - mid_t
                pred = med[h - 1] - mid_t
                st = stats[m][h]
                st["mae_f"].append(abs(med[h - 1] - g[t + h]))
                st["mae_p"].append(abs(mid_t - g[t + h]))
                if abs(actual) > 1e-9 and abs(pred) > 1e-9:
                    st["dir_n"] += 1
                    st["dir_k"] += int((actual > 0) == (pred > 0))
                    st["mom_k"] += int((actual > 0) == (mom > 0)) if abs(mom) > 1e-9 else 0
                seg = [g[t + i] for i in range(1, h + 1) if (t + i) in g]
                if seg:
                    st["maxerr"].append((max(med[:h]) - max(seg)))
    res = {"seed": SEED, "decisions": len(decisions), "markets": len(grid), "files": [f.name for f in files],
           "runtime_s": round(time.time() - t0, 1), "models": {}}
    for m, hs in stats.items():
        res["models"][m] = {}
        for h, st in hs.items():
            n = st["dir_n"]
            res["models"][m][str(h)] = {
                "directional_n": n, "directional_correct": st["dir_k"],
                "directional_accuracy": round(st["dir_k"] / n, 4) if n else None,
                "accuracy_wilson95": wilson(st["dir_k"], n),
                "momentum_correct": st["mom_k"],
                "momentum_accuracy": round(st["mom_k"] / n, 4) if n else None,
                "mae_model_c": round(100 * sum(st["mae_f"]) / len(st["mae_f"]), 3) if st["mae_f"] else None,
                "mae_persistence_c": round(100 * sum(st["mae_p"]) / len(st["mae_p"]), 3) if st["mae_p"] else None,
                "max_target_error_c_mean": round(100 * sum(st["maxerr"]) / len(st["maxerr"]), 3) if st["maxerr"] else None,
            }
    return res


if __name__ == "__main__":
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else None
    r = run(n_limit=limit)
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"zeroshot_eval_{int(time.time())}.json"
    path.write_text(json.dumps(r, indent=1), encoding="utf-8")
    print(json.dumps({"written": str(path), "decisions": r["decisions"], "markets": r["markets"],
                      "runtime_s": r["runtime_s"]}))
