"""Coinbase -> Kalshi lead-lag: correlation of 5 s Coinbase reference returns with 5 s Kalshi UP-mid changes at
lags -30..+30 s (positive lag = Coinbase leads). Research only; development markets (SCALP1 TEST refused)."""
import json, math, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_scalp as sc  # noqa: E402
from research_scalp3_tpx import markets  # noqa: E402

STEP = 5.0
LAGS = range(-30, 31, 5)


def series(m):
    rows = m["rows"]; times = [r["t"] for r in rows]
    ref, mid = [], []
    t = 0.0
    while t <= 895:
        i = sc.last_at_or_before(times, t)
        r = rows[i] if i >= 0 else None
        ok = r is not None and sc.fresh(r) and t - times[i] <= 3
        ref.append(sc.observed_ref(r, t - times[i]) if ok else None)
        mid.append(sc.mid(r, "UP") if ok else None)
        t += STEP
    return ref, mid


def main(paths, lo, hi):
    acc = {k: [0.0, 0.0, 0.0, 0] for k in LAGS}
    for m in markets(paths, lo, hi):
        ref, mid = series(m)
        dr = [None if a is None or b is None else (b / a - 1) for a, b in zip(ref, ref[1:])]
        dm = [None if a is None or b is None else b - a for a, b in zip(mid, mid[1:])]
        for lag in LAGS:
            k = int(lag / STEP)
            for i in range(len(dm)):
                j = i - k
                if 0 <= j < len(dr) and dm[i] is not None and dr[j] is not None:
                    a = acc[lag]; a[0] += dr[j] * dm[i]; a[1] += dr[j] ** 2; a[2] += dm[i] ** 2; a[3] += 1
    out = {lag: round(a[0] / math.sqrt(a[1] * a[2]), 4) if a[1] and a[2] else None for lag, a in acc.items()}
    print(json.dumps({"corr_by_lag_s(positive=Coinbase leads)": out, "n": acc[0][3]}))


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(); ap.add_argument("--paths", nargs="+"); ap.add_argument("--lo"); ap.add_argument("--hi")
    a = ap.parse_args(); main(a.paths, a.lo, a.hi)
