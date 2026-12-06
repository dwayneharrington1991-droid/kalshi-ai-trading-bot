"""Prepare private, side-oriented Engine C examples with executable Kalshi labels."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

import numpy as np

from research_bid_intervals import DELAYS, HORIZONS, materialize
from research_engine_c import load_levels, tensor_at
from research_sledgehammer_cohort import market_stream, registry, utc_now


def orient(tensor, side):
    if side == "UP":
        return tensor
    if side != "DOWN":
        raise ValueError("unknown contract side")
    reflected = tensor[..., [2, 3, 0, 1, 4]]
    reflected[..., 4] *= -1
    return reflected


def examples(tape, depth, delay, horizon, window):
    counts = Counter()
    accepted = []
    for market in tape:
        for row in materialize([market], delay)[horizon]:
            counts[row["status"]] += 1
            if row["future"] is None:
                continue
            tensor = tensor_at(*depth, row["decision_epoch"], W=window)
            if tensor is None:
                counts["missing_causal_depth"] += 1
                continue
            counts["paired"] += 1
            accepted.append((orient(tensor, row["side"]), row))
    return accepted, dict(counts)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--registry", type=Path, required=True)
    ap.add_argument("--registry-sha256", required=True)
    ap.add_argument("--phase", choices=("fit", "calibration"), required=True)
    ap.add_argument("--quotes", type=Path, required=True)
    ap.add_argument("--quotes-sha256", required=True)
    ap.add_argument("--depth", type=Path, required=True)
    ap.add_argument("--depth-sha256", required=True)
    ap.add_argument("--venue", choices=("coinbase", "kraken"), required=True)
    ap.add_argument("--delay", type=int, choices=DELAYS, required=True)
    ap.add_argument("--horizon", type=int, choices=HORIZONS, required=True)
    ap.add_argument("--window", type=int, default=100)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    try:
        plan = registry(args.registry, args.registry_sha256)
        lo, hi = plan.spans[args.phase]
        if not hi <= utc_now() < plan.spans["prospective"][0]:
            raise ValueError("prepare a mature development phase before the prospective opening")
        if not 20 <= args.window <= 300 or args.window % 10:
            raise ValueError("depth window must be 20–300 seconds and divisible by ten")
        if args.depth.is_symlink() or not args.depth.is_file() or any(
            Path(str(args.depth) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")
        ):
            raise ValueError("use a standalone, read-only exported depth snapshot")
        with args.depth.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != args.depth_sha256:
                raise ValueError("depth snapshot checksum mismatch")
        depth = load_levels(args.depth, args.venue, t0=lo, t1=hi)
        rows, counts = examples(market_stream(args.quotes, args.quotes_sha256, (lo, hi)), depth,
                                args.delay, args.horizon, args.window)
        metadata = {"schema": "engine-c-executable.v1", "counts": counts, "phase": args.phase, "venue": args.venue,
                    "registry_sha256": plan.digest, "quotes_manifest_sha256": args.quotes_sha256,
                    "depth_sha256": args.depth_sha256, "horizon": args.horizon, "delay": args.delay,
                    "window": args.window}
        if rows:
            tensors, records = zip(*rows)
            with args.out.open("xb") as stream:
                np.savez_compressed(stream, sequence=np.asarray(tensors), metadata=json.dumps(metadata),
                                    ticker=[r["ticker"] for r in records], t=[r["decision_epoch"] for r in records],
                                    side=[r["side"] for r in records],
                                    bid=[r["bid"] for r in records], bid_rise=[r["future"] > r["bid"] for r in records],
                                    future_bid=[r["future"] for r in records], adverse=[r["adverse"] for r in records])
        print(json.dumps({**metadata, "status": "EXAMPLES_WRITTEN" if rows else "NO_ELIGIBLE_EXAMPLES"}))
    except (KeyError, TypeError, ValueError, OSError) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
