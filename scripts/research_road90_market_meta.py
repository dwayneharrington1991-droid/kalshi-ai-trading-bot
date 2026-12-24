"""Official market metadata for recording-path experiments (R90-111/item 4). DEVELOPMENT ONLY.

Source: Kalshi public market endpoint (no credentials). Fetch is separate from evaluation: fetch_missing() performs the
network reads, bounded by a timeout, and writes a local cache. Evaluations read ONLY the cache (close_time_for) and never
touch the network. A ticker not in the cache yields None, and the experiment abstains with 'metadata_missing'.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

PUBLIC = "https://api.elections.kalshi.com/trade-api/v2/markets/{ticker}"
CACHE = Path.home() / ".kalshi-research" / "market_meta.json"
TICKER_RE = re.compile(r"^KXBTC15M-[A-Z0-9-]+$")
TIMEOUT_S = 15


def _parse(ts: str) -> float:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()


def _load(path: Path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")) if Path(path).exists() else {}
    except (OSError, ValueError):
        return {}


def close_time_for(ticker: str, cache_path: Path = CACHE):
    rec = _load(cache_path).get(ticker)
    return None if not rec else rec.get("close_t")


def fetch_one(ticker: str) -> dict:
    if not TICKER_RE.match(ticker):
        raise ValueError("unexpected ticker format")
    req = urllib.request.Request(PUBLIC.format(ticker=ticker), headers={"User-Agent": "research-client"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        body = json.load(r)
    m = body.get("market", body)
    if not m.get("close_time") or not m.get("open_time"):
        raise ValueError("market has no official open/close time")
    return {"open_t": _parse(m["open_time"]), "close_t": _parse(m["close_time"]),
            "status": m.get("status"), "result": m.get("result") or None,
            "settlement_ts": m.get("settlement_ts"), "fetched_at": time.time()}


def settlement_for(ticker: str, cache_path: Path = CACHE):
    """Official settlement from the cache only: {'status', 'result'} or None when not cached. Result is 'yes'/'no'
    only once the market is finalized; anything else is reported as None (never guessed)."""
    rec = _load(cache_path).get(ticker)
    if not rec:
        return None
    result = rec.get("result") if rec.get("status") == "finalized" else None
    return {"status": rec.get("status"), "result": result if result in ("yes", "no") else None}


def fetch_missing(tickers, cache_path: Path = CACHE, fetch=fetch_one, max_fetch: int = 50) -> dict:
    cache = _load(cache_path)
    done, failed = [], []
    for t in sorted(set(tickers)):
        if t in cache or len(done) >= max_fetch:
            continue
        try:
            cache[t] = fetch(t)
            done.append(t)
        except Exception as e:  # network or format problem: record nothing, report the name only
            failed.append({"ticker": t, "error": type(e).__name__})
    cache_path = Path(cache_path)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache_path.with_name(cache_path.name + ".tmp")
    tmp.write_text(json.dumps(cache, sort_keys=True), encoding="utf-8")
    os.replace(tmp, cache_path)
    return {"fetched": done, "failed": failed}
