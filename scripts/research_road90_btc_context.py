"""Receipt-clock spot trade pressure for matched Kalshi research.

A public exchange archive without a real local receipt timestamp does not satisfy
this interface. The side is the aggressive executed side, not displayed book size.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path

MAX_TAPE_BYTES = 48 * 1024 * 1024
MAX_TRADES = 450_000
SUPPORTED_FEEDS = {("binance", "BTCUSDT"), ("coinbase", "BTC-USD"), ("kraken", "BTC/USD")}
LOOKBACK = 60.
MAX_SPOT_AGE = 3.


@dataclass(frozen=True)
class Trade:
    trade_id: str
    event_at: float
    received_at: float
    price: float
    size: float
    aggressor: str


@dataclass(frozen=True)
class Interval:
    start: float
    end: float


def _finite(x):
    return type(x) in (float, int) and abs(x) <= 1e12 and math.isfinite(x)


class SpotFlow:
    def __init__(self, events, intervals):
        events, intervals = tuple(events), tuple(intervals)
        if len(events) > MAX_TRADES or not intervals or any(
            not _finite(x.start) or not _finite(x.end) or x.start >= x.end for x in intervals
        ) or any(b.start <= a.end for a, b in zip(intervals, intervals[1:])):
            raise ValueError("invalid bounded spot coverage")
        ids = set()
        times, prices, signed, volume = [], [], [0.], [0.]
        previous_event = 0.
        for trade in events:
            if (not isinstance(trade.trade_id, str) or not trade.trade_id or trade.trade_id in ids
                    or not all(_finite(v) for v in (trade.event_at, trade.received_at, trade.price, trade.size))
                    or not previous_event <= trade.event_at <= trade.received_at
                    or (times and trade.received_at < times[-1])
                    or not 0 <= trade.received_at - trade.event_at <= MAX_SPOT_AGE
                    or trade.price <= 0 or trade.size <= 0 or trade.aggressor not in ("buy", "sell")):
                raise ValueError("duplicate, unordered, stale or invalid spot trade")
            ids.add(trade.trade_id)
            previous_event = trade.event_at
            times.append(trade.received_at)
            prices.append(trade.price)
            signed.append(signed[-1] + (trade.size if trade.aggressor == "buy" else -trade.size))
            volume.append(volume[-1] + trade.size)
        self._starts = tuple(x.start for x in intervals)
        self._ends = tuple(x.end for x in intervals)
        self._times, self._prices, self._signed, self._volume = tuple(times), tuple(prices), tuple(signed), tuple(volume)

    def features(self, decision, side):
        if not _finite(decision) or side not in ("UP", "DOWN"):
            raise ValueError("invalid spot feature query")
        i = bisect_right(self._starts, decision - LOOKBACK - MAX_SPOT_AGE) - 1
        if i < 0 or self._ends[i] < decision:
            return None
        times = self._times
        j = bisect_right(times, decision)
        anchors = [bisect_right(times, decision - width) for width in (5, 15, 30, LOOKBACK)]
        pivots = [j, anchors[0], anchors[1], anchors[-1]]
        targets = [decision, decision - 5, decision - 15, decision - LOOKBACK]
        if any(k == 0 or t - times[k - 1] > MAX_SPOT_AGE for k, t in zip(pivots, targets)):
            return None
        a, b, c, d = anchors
        def imbalance(start, end):
            size = self._volume[end] - self._volume[start]
            return (self._signed[end] - self._signed[start]) / size if size > 0 else 0.
        sign = 1 if side == "UP" else -1
        short, med, long = (sign * imbalance(k, j) for k in (a, b, d))
        prev = sign * imbalance(c, b)
        p = self._prices
        ret5, ret15, ret60 = (sign * math.log(p[j - 1] / p[k - 1]) for k in (a, b, d))
        return (short, med, long, med - prev, ret5, ret15, ret60, ret5 - ret15 / 3,
                float(ret15 * med < 0), math.log1p(j - a) - math.log1p((j - d) / 12))


def _pinned(path, expected, cap):
    if path.is_symlink() or not isinstance(expected, str):
        raise ValueError("untrusted spot packet path or digest")
    with path.open("rb") as f:
        raw = f.read(cap + 1)
    if len(raw) > cap or hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("spot packet exceeds budget or checksum does not match")
    return raw


def load_phase(root, digest, plan, phase):
    root = Path(root)
    manifest = json.loads(_pinned(root / "manifest.json", digest, 128 * 1024))
    lo, hi = plan.spans[phase]
    source = manifest.get("source"), manifest.get("symbol")
    if (manifest.get("schema") != "road90-spot-receipts/1" or manifest.get("registry_sha256") != plan.digest
            or manifest.get("phase") != phase or [lo, hi] != manifest.get("span")
            or source not in SUPPORTED_FEEDS or manifest.get("clock") != "actual_local_receipt"
            or manifest.get("aggressor") != "verified_executed_side"):
        raise ValueError("unregistered spot source, receipt clock, phase or aggressor")
    intervals = tuple(Interval(*pair) for pair in manifest["continuous_intervals"])
    if any(not lo <= p.start < p.end <= hi for p in intervals):
        raise ValueError("spot coverage lies outside the admitted phase")
    raw = _pinned(root / "trades.jsonl", manifest["trades_sha256"], MAX_TAPE_BYTES)
    lines = raw.splitlines()
    if not lines or len(lines) > MAX_TRADES or len(lines) != manifest["rows"]:
        raise ValueError("spot manifest row count mismatch")
    trades = [Trade(**json.loads(line)) for line in lines]
    if any(not lo <= t.event_at <= t.received_at < hi for t in trades):
        raise ValueError("spot trade lies outside the admitted phase")
    return SpotFlow(trades, intervals)
