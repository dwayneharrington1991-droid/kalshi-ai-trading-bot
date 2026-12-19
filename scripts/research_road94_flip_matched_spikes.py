"""Development-only V0 comparison against matched ask spikes on two observed books."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

import numpy as np

from research_engine_c_streamed import preflight
from research_road90_flip_research import HORIZONS
from research_road90_phase2_master_runner import _json_bytes, _new_file
from research_road94_book_regimes import BOOK_SHA, MARKETS_SHA, grid, load
from research_road94_flip_specialist import CHECK_START, LEGACY_END, band
from research_road94_flip_v0_audit import two_sided_outcome, v0_signals


def match(books):
    v0 = set(v0_signals(books))
    pairs = []
    for (market, side), own in sorted(books.items()):
        other = books[market, "DOWN" if side == "UP" else "UP"]
        controls = defaultdict(list)
        candidates = []
        last_control = -20
        for t in range(45, len(own) - 180):
            history = np.stack((own[t-15:t+1, :2], other[t-15:t+1, :2]))
            if not np.isfinite(history).all():
                continue
            spike = own[t, 1] - own[t-5, 1]
            if spike < .01 - 1e-9:
                continue
            key = (t // 1800, band(own[t, 1]), band(other[t, 1]))
            context = np.array([spike, own[t, 1] - own[t, 0], other[t, 1] - other[t, 0],
                                own[t, 0] - own[t-15, 0], other[t, 0] - other[t-15, 0],
                                other[t, 0] - other[t-5, 0]])
            if (market, side, t) in v0:
                candidates.append((t, key, context))
            elif t - last_control >= 20 and other[t, 1] - other[t-5, 1] >= .005 - 1e-9:
                controls[key].append((t, context))
                last_control = t
        used = set()
        tolerance = np.array([.01, .01, .01, .02, .02, .01])
        for t, key, context in candidates:
            nearest = None
            for peer, vector in controls[key]:
                if peer in used or abs(t - peer) <= 20:
                    continue
                distance = np.abs(context - vector) / tolerance
                if (distance <= 1.000001).all():
                    score = (float(distance.sum()), abs(t-peer), peer)
                    nearest = score if nearest is None else min(score, nearest)
            if nearest is not None:
                peer = nearest[-1]
                used.add(peer)
                pairs.append((market, side, t, peer))
    return pairs, len(v0)


def compare(books):
    pairs, triggers = match(books)
    result = {}
    for h in HORIZONS:
        groups = defaultdict(Counter)
        for market, side, decision, control in pairs:
            own, other = books[market, side], books[market, "DOWN" if side == "UP" else "UP"]
            v0 = two_sided_outcome(own[decision:decision+h+1], other[decision:decision+h+1], h)
            peer = two_sided_outcome(own[control:control+h+1], other[control:control+h+1], h)
            counts = groups[market]
            counts["pairs"] += 1
            for i, label in enumerate(("ask_fade", "opposite_bid_above_entry")):
                a, b = v0[i], peer[i]
                counts[f"{label}_unresolved"] += int(a is None or b is None)
                if a is not None and b is not None:
                    counts[f"{label}_v0_wins"] += int(a and not b)
                    counts[f"{label}_control_wins"] += int(b and not a)
                    counts[f"{label}_both"] += int(a and b)
                    counts[f"{label}_neither"] += int(not a and not b)
        result[h] = {str(k): dict(c) for k, c in sorted(groups.items())}
    return {"all_v0_triggers": triggers, "matched_pairs": len(pairs),
            "matched_markets": len({r[0] for r in pairs}), "by_horizon_and_market": result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packet", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    preflight()
    if args.out.exists():
        raise FileExistsError(args.out)
    books = {k: grid(v) for k, v in load(args.packet).items() if CHECK_START <= k[0] < LEGACY_END}
    raw = _json_bytes({"scope": "previously_seen_public_development_books_only",
                       "source_sha256": [BOOK_SHA, MARKETS_SHA], "results": compare(books)})
    _new_file(args.out, raw)
    print(sha256(raw).hexdigest())


if __name__ == "__main__":
    main()
