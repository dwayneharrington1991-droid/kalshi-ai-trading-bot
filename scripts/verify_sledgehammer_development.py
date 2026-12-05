"""Verify a privately transferred development bundle before any model fitting."""
import argparse
from collections import Counter
import csv
import gzip
import hashlib
import json
import math
from pathlib import Path

import research_contract_price as contract
import research_scalp as sc
import research_scalp_hazard as hazard
from research_scalp3_tpx import markets
from export_sledgehammer_development import LOOKBACK

FILES = {"kalshi.jsonl.gz", "books.csv.gz", "trades.csv.gz", "cross.csv.gz",
         "xvenue.csv.gz", "paper.jsonl.gz", "master.jsonl.gz"}


def audit(root):
    manifest = json.loads((root / "manifest.json").read_text())
    lo, hi = (contract.epoch(manifest[k]) for k in ("since", "until_exclusive"))
    bounds = [contract.epoch(t) for t in (contract.TRAIN_START, contract.CALIBRATION_START,
                                          contract.TEST_START, contract.TEST_END)]
    if not bounds[0] <= lo < hi <= bounds[-1] or lo % 900 or hi % 900:
        raise ValueError("manifest windows must use eligible whole markets")
    files = manifest["files"]
    if "kalshi.jsonl.gz" not in files or files.keys() - FILES:
        raise ValueError("unknown file or missing required executable quotes")
    for name, meta in files.items():
        path = root / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size != meta["bytes"]:
            raise ValueError(f"size or path mismatch: {name}")
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != meta["sha256"]:
                raise ValueError(f"digest mismatch: {name}")

    splits = [Counter() for _ in range(3)]
    seen_markets, seen_starts = set(), set()
    purged = quote_count = 0
    for market in markets([root / "kalshi.jsonl.gz"], manifest["since"], manifest["until_exclusive"]):
        opened, closed = (contract.epoch(market[k]) for k in ("opens_at", "closes_at"))
        ticker = market["ticker"]
        quote_count += len(market["rows"])
        if (opened % 900 or not lo <= opened < closed <= hi or closed != opened + 900
                or opened in seen_starts or ticker in seen_markets or market.get("outcome") is not None
                or not set(sc.COLS).issubset(market["cols"])):
            raise ValueError("incompatible, overlapping, or outcome-bearing market")
        seen_starts.add(opened)
        seen_markets.add(ticker)
        slot = next((i for i, (a, b) in enumerate(zip(bounds, bounds[1:])) if a <= opened and closed < b), None)
        if slot is None:
            purged += 1
            continue
        report = splits[slot]
        report["markets"] += 1
        if sc.num(market.get("fee_multiplier"), 0, 10) is None:
            report["fee_unavailable_markets"] += 1
            continue
        records, counts = hazard.sample_market(market, 5, {}, {})
        report.update(counts)
        report["markets_with_delayed_fills"] += bool(records)
        report["target_events"] += sum(r["event"] == hazard.TARGET_HIT for r in records)
        report["competing_events"] += sum(r["event"] == hazard.COMPETING_EXIT for r in records)
        report["complete_target_misses"] += sum(r["event"] == hazard.NO_EVENT and r["seconds"] == hazard.DEADLINE
                                                for r in records)
    if len(seen_markets) != manifest["market_count"] or quote_count != manifest["kalshi_quote_rows"]:
        raise ValueError("quote or market counts differ from export manifest")

    flow = Counter()
    if "books.csv.gz" in files:
        with gzip.open(root / "books.csv.gz", "rt", newline="") as stream:
            for row in csv.DictReader(stream):
                stamp = float(row["ts"])
                if not math.isfinite(stamp) or not lo - LOOKBACK <= stamp < hi:
                    raise ValueError("book receipt outside the exported feature window")
                if row.get("status") == "LIVE" and row.get("venue") in ("coinbase", "kraken"):
                    flow[row["venue"] + "_live_rows"] += 1
                    if row.get("trade_cov_s") not in (None, "") and 1 <= float(row["trade_cov_s"]) <= 1.001:
                        flow[row["venue"] + "_covered_trade_seconds"] += 1
    return {"scope": [manifest["since"], manifest["until_exclusive"]], "files_verified": sorted(files),
            "purged_markets": purged, "five_second_entry_audit": dict(zip(("train", "calibration", "test"), splits)),
            "books_trade_coverage": flow,
            "minimum_hazard_market_counts_present": all(s["markets_with_delayed_fills"] >= hazard.MIN_MARKETS
                                                          and not s["fee_unavailable_markets"] for s in splits)}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("bundle_directory", type=Path)
    args = ap.parse_args()
    try:
        report = audit(args.bundle_directory)
    except (KeyError, TypeError, ValueError, OSError) as exc:
        ap.error(str(exc))
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
