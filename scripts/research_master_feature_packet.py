"""Build exact-slot MASTER v1 features from a private recorder and registered quote tape."""
import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
from pathlib import Path
import hashlib
import json

from research_lower_price_scalps import asof_quote, opportunities  # same decision selection as labels
from research_master_v1 import LOCAL_QUOTE_CLOCK
from research_scalp import SIDES, num
from research_sledgehammer_cohort import market_stream, pinned_json, protocol_digest, registry, utc_now

MAPPER = {"A": "chart2", "B": "flow", "D": "mom", "I": "tox"}
MAX_RECORDER_BYTES = 32 * 1024 * 1024


def protocol_sha256():
    return protocol_digest(Path(__file__).name, "research_lower_price_scalps.py", "research_master_v1.py",
                           "research_sledgehammer_cohort.py", "research_scalp.py")


def recorder_rows(path, digest, lo, hi):
    with path.open("rb") as stream:
        raw = stream.read(MAX_RECORDER_BYTES + 1)
    if len(raw) > MAX_RECORDER_BYTES or hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("recorder bytes or checksum mismatch")
    found = defaultdict(list)
    used = set()
    for line in raw.splitlines():
        row = json.loads(line)
        ts = num(row.get("ts"), lo, hi)
        if ts is None or ts == hi:
            raise ValueError("recorder file must contain only the registered phase")
        key = row["ticker"], ts
        if key in used:
            raise ValueError("duplicate recorder timestamp")
        used.add(key)
        found[row["ticker"]].append((ts, row))
    return {k: sorted(group) for k, group in found.items()}


def packet(tape, recordings, versions, delay):
    counts = Counter()
    packed = []
    for market in tape:
        records = recordings.get(market["ticker"], [])
        timestamps = [ts for ts, _ in records]
        for context, rows, times, _, _ in opportunities(market, delay):
            side, slot, opened = (context[k] for k in ("side", "decision", "opened"))
            if not .20 <= context["ask"] <= .65:
                continue
            current = asof_quote(rows, times, side, slot)
            if current is None:
                continue
            bid, ask, _, source = current
            _, ask_qty, _, bid_qty = SIDES[side]
            decision = opened + slot
            index = bisect_right(timestamps, decision) - 1
            engines = {}
            counts["rows"] += 1
            if index >= 0 and timestamps[index] >= decision - 30:
                rec = records[index][1]
                selected = rec["sides"].get(side, {})
                for engine, version in versions.items():
                    upstream = MAPPER[engine]
                    p = num(selected.get("scores", {}).get(upstream), 0, 1)
                    receipt = num(selected.get("engine_received_at", {}).get(upstream), decision - 30, timestamps[index])
                    if rec["versions"].get(upstream) == version and p is not None and receipt is not None:
                        engines[engine] = {"version": version, "value": p, "received_at": receipt}
            for engine in versions.keys() - engines.keys():
                counts[f"missing_{engine}"] += 1
            counts["complete"] += engines.keys() == versions.keys()
            packed.append({"ticker": context["ticker"], "opens_at": opened, "decision_at": decision, "side": side,
                           "quote_at": opened + source["t"], "quote_local_observed_at": opened + source["t"] - source["quote_age"],
                           "bid": bid, "ask": ask, "bid_size": source[bid_qty], "ask_size": source[ask_qty],
                           "engines": engines})
    return packed, dict(counts)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ("registry", "quotes", "recorder"):
        ap.add_argument(f"--{name}", type=Path, required=True)
        ap.add_argument(f"--{name}-sha256", required=True)
    ap.add_argument("--phase", choices=("fit", "calibration", "prospective"), required=True)
    ap.add_argument("--head", required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    try:
        plan = registry(args.registry, args.registry_sha256)
        cfg = pinned_json(args.registry, plan.digest)["master_v1"]
        if cfg["feature_packet_protocol_sha256"] != protocol_sha256() or cfg["quote_clock"] != LOCAL_QUOTE_CLOCK:
            raise ValueError("feature packet protocol differs from registration")
        window = plan.spans[args.phase]
        now = utc_now()
        if now < window[1] or (args.phase != "prospective" and now >= plan.spans["prospective"][0]):
            raise ValueError("phase immature or outside the development window")
        versions = cfg["versions_by_head"][args.head]
        if not versions or not versions.keys() <= MAPPER.keys():
            raise ValueError("head has unregistered recorder input channels")
        tape = market_stream(args.quotes, args.quotes_sha256, window)
        recordings = recorder_rows(args.recorder, args.recorder_sha256, *window)
        rows, counts = packet(tape, recordings, versions, cfg["executable_delay_seconds"])
        report = {"schema": "master-v1-features.v1", "registry_sha256": plan.digest, "phase": args.phase,
                  "quote_clock": LOCAL_QUOTE_CLOCK, "quote_manifest_sha256": args.quotes_sha256,
                  "recorder_sha256": args.recorder_sha256, "counts": counts, "rows": rows}
        with args.out.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, allow_nan=False)
        print(json.dumps(counts))
    except (KeyError, OSError, TypeError, ValueError) as exc:
        ap.error(str(exc))


if __name__ == "__main__":
    main()
