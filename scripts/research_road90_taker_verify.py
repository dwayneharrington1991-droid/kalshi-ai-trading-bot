"""Book-aligned verification of executed-trade taker_side semantics (R90-202).

Read-only. Rebuilds each market's YES and NO price levels from orderbook_snapshot and orderbook_delta
messages using EXACT decimal arithmetic (float accumulation left residual levels and produced crossed
books in ~99% of trades), then classifies each trade's YES price against the book at that moment:
  at_yes_ask  = 1 - best NO bid  (a buyer lifted the YES offer)
  at_yes_bid  = best YES bid     (a seller hit the YES bid, i.e. buyer lifted the NO offer)
  other       = between levels or the book moved between messages
and cross-tabulates taker_side against that position.

Finding on 2026-12-12 (one partial recording, 85,469 classified trades, no crossed books under exact decimals):
taker_side "yes" printed at the YES ask in 38,827 of 42,050 trades at a book level (~92%); taker_side "no" printed
at the YES bid in 32,928 of 36,151 (~91%). So taker_side is the outcome the aggressive buyer purchased. This is
empirical evidence from book-aligned data; the official public-trades docs do not define taker_side unambiguously.

Usage: python scripts/research_road90_taker_verify.py [recording_path]
"""
import collections
import glob
import json
import sys
import zlib
from decimal import Decimal as D
from pathlib import Path

RECDIR = Path.home() / ".kalshi-research" / "recordings"


def read_records(path: Path):
    raw = path.read_bytes()
    if path.name.endswith((".gz", ".partial")):
        text = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(raw).decode("utf-8", "replace")
    else:
        text = raw.decode("utf-8", "replace")
    for line in text.splitlines():
        try:
            yield json.loads(line)
        except Exception:  # a truncated final line in a partial file is expected
            continue


def classify(records):
    books = {}
    by_side = collections.Counter()
    by_book_side = collections.Counter()
    skipped = 0
    for r in records:
        t = r.get("type")
        m = r.get("msg") or {}
        if t == "orderbook_snapshot":
            books[m["market_ticker"]] = {
                "yes": {D(p): D(s) for p, s in m.get("yes_dollars_fp", [])},
                "no": {D(p): D(s) for p, s in m.get("no_dollars_fp", [])},
            }
        elif t == "orderbook_delta":
            b = books.get(m.get("market_ticker"))
            if b is None:
                continue
            side, price, delta = m["side"], D(m["price_dollars"]), D(m["delta_fp"])
            b[side][price] = b[side].get(price, D(0)) + delta
            if b[side][price] <= D(0):
                b[side].pop(price, None)
        elif t == "trade":
            b = books.get(m.get("market_ticker"))
            yes_live = [p for p, s in b["yes"].items() if s > 0] if b else []
            no_live = [p for p, s in b["no"].items() if s > 0] if b else []
            if not yes_live or not no_live:
                skipped += 1
                continue
            yes_bid, yes_ask = max(yes_live), D(1) - max(no_live)
            price = D(m["yes_price_dollars"])
            pos = "at_yes_ask" if price == yes_ask else ("at_yes_bid" if price == yes_bid else "other")
            by_side[(m.get("taker_side"), pos)] += 1
            by_book_side[(m.get("taker_book_side"), pos)] += 1
    return by_side, by_book_side, skipped


def main():
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(sorted(glob.glob(str(RECDIR / "ws_*.jsonl.gz*")))[-1])
    by_side, by_book_side, skipped = classify(read_records(path))
    out = {
        "file": path.name,
        "classified": sum(by_side.values()),
        "skipped_no_book": skipped,
        "taker_side": {f"{k[0]}|{k[1]}": v for k, v in sorted(by_side.items(), key=str)},
        "taker_book_side": {f"{k[0]}|{k[1]}": v for k, v in sorted(by_book_side.items(), key=str)},
    }
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
