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
            "status": m.get("status"), "fetched_at": time.time()}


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
