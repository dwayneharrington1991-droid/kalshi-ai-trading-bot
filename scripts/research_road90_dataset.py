"""Causal decision dataset from the high-resolution recording (research only).

Each market is evaluated on BOTH sides:
  YES (UP):   entry = YES ask,  exit bid = YES bid.
  NO (DOWN):  entry = NO ask = 1 - YES bid,  exit bid = NO bid = 1 - YES ask.

Decision points are every DECISION_STEP seconds on the observed book. Features use only messages
received at or before the decision time. Labels look forward and are never used as features.

Label (executable bid touch, not a fill): hit = 1 when the side's observed exit bid reaches
entry + T/100 at any point within H seconds after the decision; 0 when observed and not reached.

A candidate is excluded (unresolved, never counted as a miss) when:
  - the quote used at decision time is older than MAX_QUOTE_AGE_S,
  - the market's venue close time falls before t + H (no prediction beyond closure),
  - the stream ends before t + H, or has an unobserved gap longer than MAX_COVERAGE_GAP_S in the window,
  - the target exceeds 0.99,
  - the entry ask is above the 70-cent cap.

Timing: open and close come from venue metadata recorded by the recorder (market_metadata). The first
observed message is stored separately as first_observed_at and is never used as the open time.
"""
from __future__ import annotations

import bisect
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from research_road90_book import Book, iter_records
from research_road90_depth import depth_features, wall_depletion

DEPTH_LEVELS = 10  # top-k levels for depth imbalance and walls (R90-204)
from research_road90_trades import TAKER_BUY_SIDE  # verified against book-aligned data (R90-202)

CVD_WINDOWS = (60, 120)  # cvd_60 / cvd_120 are RESEARCH-ONLY until the taker mapping is confirmed on a second recording (R90-203)

DECISION_STEP = 15.0
MAX_QUOTE_AGE_S = 10.0
MAX_COVERAGE_GAP_S = 10.0
ENTRY_CAP = 0.70
BANDS = {"20-29": (0.20, 0.29), "30-35": (0.30, 0.35), "36-45": (0.36, 0.45),
         "46-55": (0.46, 0.55), "56-65": (0.56, 0.65), "35-45_registered": (0.35, 0.45)}
TARGET_CENTS = (5, 10, 15, 20, 25, 30, 35, 40)
HORIZONS = (120, 180, 210, 240, 270, 300)
MOMENTUM_WINDOWS = (30, 60, 120, 180)


def _epoch(iso: str | None):
    if not iso:
        return None
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def build(paths, audit=None, settlements=None) -> list:
    """Return labeled candidate rows for both sides. If `audit` (a Counter) is given, every
    non-labeled candidate is counted under a reason code instead of disappearing."""
    audit = Counter() if audit is None else audit
    series: dict = {}      # ticker -> list of (received, yes_bid, yes_ask, yes_bid_size, yes_ask_size)
    first_seen: dict = {}
    meta: dict = {}
    books: dict = {}
    trades: dict = {}      # ticker -> list of (received, signed count) from the verified trade channel
    trade_active = False   # trade channel acknowledged on the current connection
    subscribed_now: set = set()  # markets subscribed on the current connection
    open_since: dict = {}  # ticker -> start of its current covered interval
    intervals: dict = {}   # ticker -> [(start, end)] covered intervals; end None = still open at end of data
    for path in sorted(paths):
        for rec in iter_records(Path(path)):
            rtype = rec.get("type")
            received = float(rec.get("received_at", 0.0))
            # Trade-coverage intervals (90173): a market is covered only while the trade channel is acknowledged
            # and the market is subscribed on the same connection. Any reconnect, gap or stop closes every interval.
            if rtype == "subscribed" and (rec.get("msg") or {}).get("channel") == "trade":
                trade_active = True
                for tk in subscribed_now:
                    open_since.setdefault(tk, received)
            elif rtype == "rotation_subscribe":
                for tk in rec.get("tickers") or []:
                    subscribed_now.add(tk)
                    if trade_active:
                        open_since.setdefault(tk, received)
            elif rtype in COVERAGE_BREAKS or (rtype == "trade" and str(rec.get("seq_status", "")).startswith("gap")):
                for tk, s0 in open_since.items():
                    intervals.setdefault(tk, []).append((s0, received))
                open_since.clear()
                subscribed_now.clear()
                trade_active = False
            if rtype == "trade":
                m = rec.get("msg") or {}
                tk = m.get("market_ticker")
                if tk and m.get("taker_side") in ("yes", "no") and m.get("count_fp") is not None:
                    sign = 1.0 if m["taker_side"] == TAKER_BUY_SIDE else -1.0
                    trades.setdefault(tk, []).append((received, sign * float(m["count_fp"])))
                continue
            if rtype == "market_metadata":
                meta[rec["ticker"]] = {"open_time": _epoch(rec.get("open_time")),
                                       "close_time": _epoch(rec.get("close_time")),
                                       "open_iso": rec.get("open_time"), "close_iso": rec.get("close_time")}
                continue
            if rtype in ("connected", "gap_invalidated"):
                for b in books.values():
                    b.invalidate()
                continue
            if rtype not in ("orderbook_snapshot", "orderbook_delta"):
                continue
            ticker = rec["msg"].get("market_ticker")
            if not ticker:
                continue
            first_seen.setdefault(ticker, received)
            book = books.setdefault(ticker, Book(ticker))
            if rtype == "orderbook_snapshot":
                book.apply_snapshot(rec["msg"], received)
            else:
                if rec.get("seq_status", "").startswith("gap") or rec.get("seq_status") == "reset-or-duplicate":
                    book.invalidate()
                book.apply_delta(rec["msg"], received)
            top = book.top()
            if top is None:
                continue
            s = series.setdefault(ticker, [])
            if not s or received - s[-1][0] >= 0.5:
                s.append((received, top["bid"], top["ask"], top["bid_size"], top["ask_size"],
                          depth_features(book, DEPTH_LEVELS)))
    rows = []
    for ticker, s in series.items():
        rows.extend(_market_rows(ticker, s, first_seen.get(ticker), meta.get(ticker), audit))
    for tk, s0 in open_since.items():
        intervals.setdefault(tk, []).append((s0, None))
    index = {tk: _cvd_index(v) for tk, v in trades.items()}
    for row in rows:
        idx = index.get(row["ticker"])
        for w in CVD_WINDOWS:
            row[f"cvd_{w}"] = _cvd_at(idx, row["t"], w, intervals.get(row["ticker"]))
    vindex = {tk: _side_volume_index(v) for tk, v in trades.items()}
    for row in rows:
        vidx = vindex.get(row["ticker"])
        covered = _covered(intervals.get(row["ticker"]), row["t"], 60.0)
        vol = _buyer_volume_at(vidx, row["t"], 60.0, row["side"]) if covered else None
        row["absorption_flag_60s"] = _absorption_flag(vol, row.get("depth_same_wall_depletion_60s")) if covered else None
    apply_settlement_labels(rows, settlements)
    return rows


def apply_settlement_labels(rows: list, settlements: dict | None) -> None:
    """Label only (R90-206): did the bought side settle in its favour? The official settlement is known after close
    and is never a feature. None unless the market is finalized with a yes/no result."""
    for row in rows:
        st = (settlements or {}).get(row["ticker"])
        result = st.get("result") if st else None
        row["settled_side_win"] = int((row["side"] == "yes") == (result == "yes")) if result in ("yes", "no") else None


def _cvd_index(items: list):
    """Sorted receipt times and prefix sums of signed trade size (built once per market)."""
    items = sorted(items)
    times = [t for t, _ in items]
    cum = [0.0]
    for _, v in items:
        cum.append(cum[-1] + v)
    return times, cum


COVERAGE_BREAKS = ("connecting", "connected", "reconnect", "gap_invalidated", "stopped", "session_end")


def _covered(intervals, t: float, window_s: float) -> bool:
    """True only when the whole window (t - window_s, t] lies inside ONE covered interval. A reconnect, sequence gap or
    unacknowledged subscription anywhere in the window makes it MISSING, never zero (Codex reproduction, 90173)."""
    if not intervals:
        return False
    start = t - window_s
    return any(s <= start and (e is None or e >= t) for s, e in intervals)


def _cvd_at(idx, t: float, window_s: float, intervals):
    """Causal signed volume over (t - window_s, t]. None (missing) unless the whole window is covered."""
    if not _covered(intervals, t, window_s):
        return None
    if idx is None:
        return 0.0  # covered period with no trades in this market
    times, cum = idx
    hi = bisect.bisect_right(times, t)
    lo = bisect.bisect_right(times, t - window_s)
    return cum[hi] - cum[lo]


def _side_points(s: list, side: str):
    """Side-specific (time, entry_ask, exit_bid, entry_size, exit_size) series from YES top-of-book."""
    if side == "yes":
        return [(p[0], p[2], p[1], p[4], p[3], p[5]) for p in s]          # ask, bid, sizes, raw YES depth
    return [(p[0], round(1.0 - p[1], 4), round(1.0 - p[2], 4), p[3], p[4], p[5]) for p in s]


def _same_wall(d, side: str):
    """(price, size) of the wall on the side being bought: the YES bid wall for yes, the YES ask wall for no."""
    if side == "yes":
        return d["bid_wall_price"], d["bid_wall_size"]
    return d["ask_wall_price"], d["ask_wall_size"]


def _wall_depletion_at(pts: list, times: list, i: int, side: str, window_s: float):
    """Fraction of the same-side wall removed over the last window_s seconds, causal. Compared only when the
    wall is at the same price at both times (a moved wall is a different wall: None). Missing depth gives None."""
    cur = pts[i][5]
    j = bisect.bisect_right(times, times[i] - window_s) - 1
    if cur is None or j < 0 or pts[j][5] is None:
        return None
    cur_p, cur_s = _same_wall(cur, side)
    prev_p, prev_s = _same_wall(pts[j][5], side)
    if abs(prev_p - cur_p) > 1e-9:
        return None
    return wall_depletion(prev_s, cur_s)


def _opposing_levels(d, side: str):
    """YES-price levels the buyer of `side` consumes: YES asks for yes; YES bids for no (NO asks sit at 1 - YES bid)."""
    if d is None:
        return None
    return set(d["ask_levels"]) if side == "yes" else set(d["bid_levels"])


def _sweep_at(pts: list, times: list, i: int, side: str, window_s: float):
    """Heuristic (research only): opposing price levels present `window_s` seconds ago that are gone now.
    Removal can be a fill or a cancellation; the book cannot tell them apart. None when depth is missing."""
    j = bisect.bisect_right(times, times[i] - window_s) - 1
    if j < 0:
        return None
    prev, cur = _opposing_levels(pts[j][5], side), _opposing_levels(pts[i][5], side)
    if prev is None or cur is None:
        return None
    return len(prev - cur)


def _side_volume_index(items: list):
    """Prefix sums of buyer-initiated volume for YES buys and NO buys, from signed trade sizes."""
    items = sorted(items)
    times = [t for t, _ in items]
    yes_cum, no_cum = [0.0], [0.0]
    for _, v in items:
        yes_cum.append(yes_cum[-1] + max(v, 0.0))
        no_cum.append(no_cum[-1] + max(-v, 0.0))
    return times, yes_cum, no_cum


def _buyer_volume_at(vidx, t: float, window_s: float, side: str):
    if vidx is None:
        return 0.0
    times, yes_cum, no_cum = vidx
    cum = yes_cum if side == "yes" else no_cum
    return cum[bisect.bisect_right(times, t)] - cum[bisect.bisect_right(times, t - window_s)]


ABSORPTION_MIN_VOLUME = 10.0      # contracts of same-side buying in the window (research heuristic)
ABSORPTION_MAX_DEPLETION = 0.10   # same-side wall lost less than this fraction over the window


def _absorption_flag(volume, depletion):
    """1 when buyers hit the book in the window yet the same-side wall barely depleted (heuristic, research only).
    None when the wall or the trade coverage is missing."""
    if depletion is None or volume is None:
        return None
    return int(volume >= ABSORPTION_MIN_VOLUME and depletion < ABSORPTION_MAX_DEPLETION)


def _side_depth(d, side: str) -> dict:
    """Depth columns from the perspective of the side being bought (research only, R90-204)."""
    keys = ("depth_imbalance_k", "depth_same_wall_size", "depth_opp_wall_size", "depth_same_k", "depth_opp_k")
    if d is None:
        return {k: None for k in keys}
    if side == "yes":
        return dict(zip(keys, (d["imbalance_k"], d["bid_wall_size"], d["ask_wall_size"], d["depth_bid_k"], d["depth_ask_k"])))
    return dict(zip(keys, (-d["imbalance_k"], d["ask_wall_size"], d["bid_wall_size"], d["depth_ask_k"], d["depth_bid_k"])))


def _market_rows(ticker, s, first_observed, meta, audit) -> list:
    out = []
    if not s:
        return out
    close_t = meta["close_time"] if meta else None
    open_t = meta["open_time"] if meta else None
    last = s[-1][0]
    for side in ("yes", "no"):
        pts = _side_points(s, side)
        times = [p[0] for p in pts]
        t = s[0][0] + DECISION_STEP
        while t <= last:
            i = bisect.bisect_right(times, t) - 1
            if i < 0:
                t += DECISION_STEP
                continue
            received, ask, bid, ask_size, bid_size = pts[i][:5]
            age = t - received
            entry = ask
            if age > MAX_QUOTE_AGE_S:
                audit[f"{side}:stale_quote"] += 1
            elif entry > ENTRY_CAP:
                audit[f"{side}:above_70c_cap"] += 1
            else:
                band_names = [name for name, (lo, hi) in BANDS.items() if lo - 1e-9 <= entry <= hi + 1e-9]
                if not band_names:
                    audit[f"{side}:outside_entry_bands"] += 1
                else:
                    out.extend(_candidate(ticker, side, t, i, pts, times, entry, bid, ask_size, bid_size,
                                          age, band_names, first_observed, open_t, close_t, last, audit))
            t += DECISION_STEP
    return out


def _candidate(ticker, side, t, i, pts, times, entry, bid, ask_size, bid_size, age, band_names,
               first_observed, open_t, close_t, last, audit) -> list:
    row = {
        "ticker": ticker, "side": side, "t": round(t, 3), "entry_ask": entry, "exit_bid_now": bid,
        "spread": round(entry - bid, 4), "entry_size": ask_size, "exit_size": bid_size,
        "quote_age_s": round(age, 3), "bands": band_names,
        "first_observed_at": first_observed,
        "open_time": open_t, "close_time": close_t,
        "elapsed_from_open_s": round(t - open_t, 3) if open_t else None,
        "remaining_to_close_s": round(close_t - t, 3) if close_t else None,
    }
    row.update(_side_depth(pts[i][5], side))
    row["depth_same_wall_depletion_60s"] = _wall_depletion_at(pts, times, i, side, window_s=60.0)
    row["sweep_levels_consumed_5s"] = _sweep_at(pts, times, i, side, window_s=5.0)
    for w in MOMENTUM_WINDOWS:
        j = bisect.bisect_right(times, t - w) - 1
        row[f"mom_{w}s"] = round(pts[i][2] - pts[j][2], 4) if j >= 0 else None
    # Causal range over the prior 120 s of observed exit bids (decision-time information only).
    lo_idx = bisect.bisect_left(times, t - 120.0)
    prior = [p[2] for p in pts[lo_idx:i + 1]]
    row["max_bid_120s"] = max(prior) if prior else None
    row["min_bid_120s"] = min(prior) if prior else None
    row["range_120s"] = round(max(prior) - min(prior), 4) if prior else None
    labels = {}
    if close_t is None:
        audit[f"{side}:no_venue_close_time"] += 1
        return []                          # closure cannot be checked: withheld, counted
    for H in HORIZONS:
        if t + H > close_t:
            audit[f"{side}:h{H}:past_market_close"] += 1
            continue
        if last < t + H:
            audit[f"{side}:h{H}:stream_ended_before_horizon"] += 1
            continue
        end = bisect.bisect_right(times, t + H)
        window = times[i:end] + [t + H]
        if max(b - a for a, b in zip(window, window[1:])) > MAX_COVERAGE_GAP_S:
            audit[f"{side}:h{H}:coverage_gap"] += 1
            continue
        future_bids = [p[2] for p in pts[i + 1:end]]
        for T in TARGET_CENTS:
            target = round(entry + T / 100.0, 4)
            if target > 0.99:
                audit[f"{side}:t{T}c:target_above_99c"] += 1
                continue
            labels[f"hit_{H}s_{T}c"] = int(any(b >= target - 1e-9 for b in future_bids))
    if not labels:
        audit[f"{side}:no_labelable_horizon"] += 1
        return []
    audit[f"{side}:labeled_candidate"] += 1
    return [{**row, **labels}]


def write_jsonl(rows: list, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
