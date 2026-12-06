"""Exact output parity of the bounded depth_view/levels selection against the previous full-sort implementation."""
import random
from decimal import Decimal

from src.signals_display import orderbook_live as ob


def _ref_levels(book, n=ob.TOP):
    return (sorted(book.bids.items(), key=lambda kv: -kv[0])[:n], sorted(book.asks.items(), key=lambda kv: kv[0])[:n])


def _ref_depth_view(book, now, prev_walls=None, recent_trades=None):
    """The pre-optimization depth_view, verbatim except for calling _ref_levels."""
    bids, asks = _ref_levels(book, ob.TOP)
    fresh = book.freshness(now)
    view = {"venue": book.venue, "status": fresh, "resyncs": book.resyncs,
            "last_event": book.last_event, "last_receipt": book.last_receipt,
            "age_s": round(now - book.last_event, 3) if book.last_event else None}
    if fresh != "LIVE":
        return view, {}

    def ladder(levels):
        cum, out = Decimal(0), []
        for p, q in levels:
            cum += q
            out.append([float(p), float(q), float(cum)])
        return out
    lb, la = ladder(bids), ladder(asks)
    best_bid, best_ask = bids[0][0], asks[0][0]
    mid = (best_bid + best_ask) / 2

    def band(levels, frac):
        lo, hi = mid * (1 - Decimal(str(frac))), mid * (1 + Decimal(str(frac)))
        return float(sum(q for p, q in levels if lo <= p <= hi))
    allb, alla = sorted(book.bids.items(), key=lambda kv: -kv[0]), sorted(book.asks.items(), key=lambda kv: kv[0])
    bands = {}
    for frac in (0.0005, 0.001, 0.0025, 0.005):
        b, a = band(allb, frac), band(alla, frac)
        bands[f"{frac*100:.2f}%"] = {"bid_btc": round(b, 6), "ask_btc": round(a, 6),
                                     "imbalance": round((b - a) / (b + a), 4) if b + a else None}
    return {"bands": bands, "bids": lb, "asks": la, "mid": float(mid)}, None


def _book(rng, n, spread_step):
    b = ob.Book("Coinbase BTC-USD")
    mid = Decimal("97000.00")
    for i in range(n):
        b.apply("bid", (mid - Decimal("0.01") - Decimal(str(round(i * spread_step * (0.5 + rng.random()), 2)))),
                Decimal(str(round(rng.random() * 3, 8))))
        b.apply("ask", (mid + Decimal("0.01") + Decimal(str(round(i * spread_step * (0.5 + rng.random()), 2)))),
                Decimal(str(round(rng.random() * 3, 8))))
    b.status, b.last_event, b.last_receipt = "OK", 1000.0, 1000.1
    return b


def test_levels_and_bands_match_full_sort_exactly():
    rng = random.Random(7)
    for n, step in ((1, 0.5), (5, 50.0), (25, 1.0), (400, 3.0), (3000, 0.4), (3000, 0.01)):
        book = _book(rng, n, step)
        assert book.levels() == _ref_levels(book)
        assert book.levels(3) == _ref_levels(book, 3)
        view, _ = ob.depth_view(book, 1000.5, {}, None)
        ref, _ = _ref_depth_view(book, 1000.5)
        assert view["status"] == "LIVE"
        assert view["bands"] == ref["bands"] and view["bids"] == ref["bids"] and view["asks"] == ref["asks"]
        assert view["mid"] == ref["mid"]


def test_non_live_book_unchanged():
    book = ob.Book("Kraken BTC/USD", depth=ob.KRAKEN_DEPTH)
    view, walls = ob.depth_view(book, 1000.0)
    assert view["status"] == "CONNECTING" and walls == {}
