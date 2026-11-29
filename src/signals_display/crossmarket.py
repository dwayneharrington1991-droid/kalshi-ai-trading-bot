"""Cross-market context for BTC research (information inputs only; the bot predicts Bitcoin only).

Pure helpers shared by the collector (scripts/crossmarket_service.py) and research scorers. Nothing here is imported
by the live prediction path. A feature is None whenever its inputs are missing or stale at the cutoff; prices are
never forward-filled beyond MAX_AGE_S and never invented.
"""
import math
import re
from datetime import datetime

PRODUCTS = ("BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD", "BNB-USD", "DOGE-USD", "PAXG-USD")
ALTS = ("ETH-USD", "SOL-USD", "XRP-USD", "BNB-USD", "DOGE-USD")
GOLD_PROXY = "PAXG-USD"            # tokenized gold, trades 24/7 on Coinbase; a proxy, not spot XAU
WINDOWS = (5, 15, 30, 60, 120, 300)
MAX_AGE_S = 10.0                   # a price older than this at a point in time is unavailable there
GOLD_MAX_AGE_S = 120.0             # PAXG trades thinly; its own, wider freshness bound


_ISO = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:\d{2})$")


def _ts(v):
    """ISO-8601 with any number of fractional digits (Coinbase sends nanoseconds); timezone required."""
    m = _ISO.match(str(v))
    if not m:
        return None
    frac = (m.group(2) or "0")[:6].ljust(6, "0")
    tz = "+00:00" if m.group(3) == "Z" else m.group(3)
    try:
        return datetime.fromisoformat(f"{m.group(1)}.{frac}{tz}").timestamp()
    except ValueError:
        return None


def parse_ticker(msg, received_ts):
    """Coinbase Advanced Trade `ticker` message -> list of (product, price, bid, ask, event_ts, received_ts).
    Rejects malformed prices, missing timestamps and events stamped after receipt."""
    if not isinstance(msg, dict) or msg.get("channel") != "ticker":
        return []
    event = _ts(msg.get("timestamp"))
    if event is None or event > received_ts + 1.0:
        return []
    out = []
    for ev in msg.get("events") or []:
        for t in ev.get("tickers") or []:
            try:
                price = float(t["price"])
                bid = float(t["best_bid"]) if t.get("best_bid") not in (None, "") else None
                ask = float(t["best_ask"]) if t.get("best_ask") not in (None, "") else None
            except (KeyError, TypeError, ValueError):
                continue
            if t.get("product_id") in PRODUCTS and math.isfinite(price) and price > 0:
                out.append((t["product_id"], price, bid, ask, event, received_ts))
    return out


def price_at(rows, t, max_age=MAX_AGE_S):
    """rows: chronological (ts_second, price, received_ts). Last price RECEIVED at/before t, if <= max_age old."""
    best = None
    for _, price, rts in rows:
        if rts <= t:
            best = (price, rts)
        else:
            break
    if best is None or t - best[1] > max_age:
        return None
    return best[0]


def features(series, cutoff):
    """series: product -> chronological (ts_second, price, received_ts) rows received up to the cutoff.
    Returns a dict of named causal features (None when unavailable)."""
    def ret(p, w, age):
        a, b = price_at(series.get(p, []), cutoff - w, age), price_at(series.get(p, []), cutoff, age)
        return math.log(b / a) if a and b else None

    out = {}
    btc = {w: ret("BTC-USD", w, MAX_AGE_S) for w in WINDOWS}
    for p in ALTS + (GOLD_PROXY,):
        age = GOLD_MAX_AGE_S if p == GOLD_PROXY else MAX_AGE_S
        key = p.split("-")[0].lower()
        for w in WINDOWS:
            r = ret(p, w, age)
            out[f"xm_{key}_ret_{w}s"] = r
            out[f"xm_btc_minus_{key}_{w}s"] = btc[w] - r if r is not None and btc[w] is not None else None
    for w in WINDOWS:
        alts = [out[f"xm_{p.split('-')[0].lower()}_ret_{w}s"] for p in ALTS]
        alts = [r for r in alts if r is not None]
        out[f"xm_alt_mean_ret_{w}s"] = sum(alts) / len(alts) if len(alts) >= 3 else None
        out[f"xm_alt_agree_btc_{w}s"] = (sum(1 for r in alts if btc[w] is not None and r * btc[w] > 0) / len(alts)
                                        if len(alts) >= 3 and btc[w] not in (None, 0) else None)
    return out
