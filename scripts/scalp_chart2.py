"""Engine A live features for the frozen XEX-CHART2 model (shadow). Pure-Python copy of the CHART2 part of
research_xex.extra_features (a test asserts identical values), fed from the collector's per-second Coinbase rows
(orderbook_research.sqlite3, WAL; incremental indexed reads of new rows only)."""
import bisect
import sqlite3
from pathlib import Path

FEATURES = ("a_vwap_dev", "a_atr_ratio_x_mom", "a_eff300", "a_range_pos", "a_div60")
DB = Path.home() / "dual-ai-alerts" / "orderbook_research.sqlite3"
KEEP_S = 1800.0


class Series:
    def __init__(self):
        self.t, self.v = [], []


def window(ser, T, w):
    if not ser or not ser.t:
        return []
    lo, hi = bisect.bisect_right(ser.t, T - w), bisect.bisect_right(ser.t, T)
    return ser.v[lo:hi]


def chart2(books, T, sg, opens, k_mom120):
    """books: {("coinbase", key): Series} for mid, buy_1s, sell_1s, cvd. Same arithmetic as research_xex."""
    out = dict.fromkeys(FEATURES)
    mid = books.get(("coinbase", "mid"))
    m300 = window(mid, T, 300)
    if len(m300) < 150:
        return out
    buy, sell = books.get(("coinbase", "buy_1s")), books.get(("coinbase", "sell_1s"))
    vol300 = [a + b for a, b in zip(window(buy, T, 300), window(sell, T, 300))]
    now = m300[-1]
    if len(vol300) == len(m300) and sum(vol300) > 0:
        vwap = sum(m * v for m, v in zip(m300, vol300)) / sum(vol300)
        out["a_vwap_dev"] = sg * (now / vwap - 1) * 1e4
    steps = [abs(b - a) for a, b in zip(m300[::15], m300[15::15])]
    m60 = m300[-60:]
    steps60 = [abs(b - a) for a, b in zip(m60[::15], m60[15::15])]
    net300 = now - m300[0]
    if steps and sum(steps) > 0:
        eff = abs(net300) / sum(steps)
        out["a_eff300"] = sg * (1 if net300 > 0 else -1) * eff
        if steps60 and k_mom120 is not None:
            out["a_atr_ratio_x_mom"] = (sum(steps60) / len(steps60)) / (sum(steps) / len(steps)) * k_mom120
    mk = window(mid, T, max(1.0, T - opens + 1))
    if mk:
        hi, lo = max(mk), min(mk)
        if hi > lo:
            out["a_range_pos"] = sg * ((now - lo) / (hi - lo) - 0.5) * 2
    cvd = books.get(("coinbase", "cvd"))
    c60 = window(cvd, T, 60)
    if c60 and len(m60) > 1:
        r60, dc = m60[-1] - m60[0], c60[-1] - c60[0]
        sgn = lambda x: (x > 0) - (x < 0)
        out["a_div60"] = sg * (sgn(dc) - sgn(r60)) / 2
    return out


class CoinbaseHistory:
    """Last 30 min of per-second Coinbase rows; incremental reads (ts > last seen) on a read-only connection."""

    def __init__(self, path=None):
        self.path, self.db, self.last_ts = Path(path or DB), None, 0.0
        self.books = {("coinbase", k): Series() for k in ("mid", "buy_1s", "sell_1s", "cvd")}

    def refresh(self, now):
        if self.db is None:
            self.db = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, timeout=2, check_same_thread=False)
        since = max(self.last_ts, now - KEEP_S)
        rows = self.db.execute("SELECT ts, mid, buy_1s, sell_1s, cvd FROM book_seconds WHERE ts > ? AND venue='coinbase' "
                               "AND status='LIVE' ORDER BY ts", (since,)).fetchall()
        for ts, mid, b, s, c in rows:
            for key, val in (("mid", mid), ("buy_1s", b), ("sell_1s", s), ("cvd", c)):
                if val is not None:
                    ser = self.books[("coinbase", key)]
                    ser.t.append(ts)
                    ser.v.append(float(val))
            self.last_ts = max(self.last_ts, ts)
        for ser in self.books.values():          # bounded memory: keep only the last 30 minutes
            cut = bisect.bisect_right(ser.t, now - KEEP_S)
            if cut:
                del ser.t[:cut]
                del ser.v[:cut]
        return len(rows)
