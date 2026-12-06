"""Digest-pinned cohort intake for newly registered research, without deploy hooks."""
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
from pathlib import Path

import research_contract_price as contract
from research_scalp import num
from research_scalp3_tpx import markets

SPLITS = ("fit", "calibration", "prospective")
MARKET_SECONDS = 900
# Known historical/explored periods. A shared registry must additionally list
# any other restricted intervals for the proposed fresh research cohort.
KNOWN_EXCLUSIONS = (
    ("2026-12-01T00:00:00Z", "2026-12-07T00:00:00Z"),
)


def pinned_json(path, expected):
    raw = path.read_bytes()
    if not expected or hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f"pinned SHA-256 mismatch for {path.name}")
    return json.loads(raw)


def span(values, *, market_aligned=False):
    start, end = (contract.epoch(value) for value in values)
    if start >= end or (market_aligned and (start % MARKET_SECONDS or end % MARKET_SECONDS)):
        raise ValueError("invalid cohort boundary")
    return start, end


@dataclass(frozen=True)
class Registry:
    digest: str
    spans: dict
    frozen: float


def registry(path, digest):
    plan = pinned_json(path, digest)
    if plan["schema"] != "sledgehammer-cohort.v1" or set(plan["windows"]) != set(SPLITS):
        raise ValueError("unsupported cohort registry")
    windows = {key: span(plan["windows"][key], market_aligned=True) for key in SPLITS}
    used = list(windows.values())
    if any(a[1] > b[0] for a, b in zip(used, used[1:])):
        raise ValueError("cohorts must be disjoint and chronological")
    if not isinstance(plan["protected_windows"], dict) or not plan["protected_windows"]:
        raise ValueError("the shared protected-window inventory is required")
    excluded = [span(x) for x in (*KNOWN_EXCLUSIONS, *plan["protected_windows"].values())]
    if any(a < d and c < b for a, b in used for c, d in excluded):
        raise ValueError("cohort overlaps an explored or protected interval")
    frozen = contract.epoch(plan["registered_at"])
    if frozen >= windows["prospective"][0]:
        raise ValueError("registry must be frozen strictly before the prospective opening")
    return Registry(digest, windows, frozen)


def market_stream(root, digest, window):
    """Open one phase only, after binding the declared range and exact quote archive."""
    manifest = pinned_json(root / "manifest.json", digest)
    lo, hi = span((manifest["since"], manifest["until_exclusive"]), market_aligned=True)
    if (lo, hi) != window:
        raise ValueError("bundle must match one registered phase exactly")
    file = root / "kalshi.jsonl.gz"
    declared = manifest["files"][file.name]
    if file.is_symlink() or not file.is_file() or file.stat().st_size != declared["bytes"]:
        raise ValueError("quote archive path or size mismatch")
    with file.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != declared["sha256"]:
            raise ValueError("quote archive digest mismatch")
    seen = set()
    previous = None
    quote_count = 0
    for market in markets([file], manifest["since"], manifest["until_exclusive"]):
        start, close = (contract.epoch(market[key]) for key in ("opens_at", "closes_at"))
        ticker = market["ticker"]
        if (not lo <= start < close <= hi or start % MARKET_SECONDS or close != start + MARKET_SECONDS
                or ticker in seen or (previous is not None and start <= previous) or market.get("outcome") is not None
                or num(market.get("fee_multiplier"), 0, 10) is None):
            raise ValueError("duplicate, unordered, outcome-bearing, or invalid market")
        seen.add(ticker)
        previous = start
        quote_count += len(market["rows"])
        yield market
    if len(seen) != manifest["market_count"] or quote_count != manifest["kalshi_quote_rows"]:
        raise ValueError("archive counts do not match its manifest")


def utc_now():
    return datetime.now().timestamp()


def protocol_digest(*files):
    folder = Path(__file__).resolve().parent
    digest = hashlib.sha256()
    for name in files:
        digest.update(hashlib.sha256((folder / name).read_bytes()).digest())
    return digest.hexdigest()
