"""Feature parity: do the two book-derived top-of-book computations agree on the same recorded messages? (research only)

The live recorder writes raw messages only (scripts/research_road90_ws_recorder.py). Book features are derived from
those messages by two existing implementations:
  converter: research_road90_book.Book.top()           (used by research_road90_dataset)
  engine:    research_road90_tensor.levels_from_book    (used by the engine input tensor)
This replays a recording through Book and, after every message, checks that both produce identical best bid, best ask,
bid size and ask size. A mismatch is a real divergence between the paths the dataset and the engines use.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_book as BK  # noqa: E402
import research_road90_tensor as TN  # noqa: E402


def compare_recording(path: Path, max_events: int | None = None) -> dict:
    books: dict = {}
    counts = {"events": 0, "compared": 0, "both_none": 0, "one_none": 0, "mismatch": 0, "examples": []}
    for rec in BK.iter_records(path):
        if max_events is not None and counts["events"] >= max_events:
            break
        rtype = rec.get("type")
        received = float(rec.get("received_at", 0.0))
        if rtype in ("orderbook_snapshot", "orderbook_delta"):
            ticker = rec["msg"]["market_ticker"]
            book = books.setdefault(ticker, BK.Book(ticker))
            if rtype == "orderbook_snapshot":
                book.apply_snapshot(rec["msg"], received)
            else:
                if rec.get("seq_status", "").startswith("gap") or rec.get("seq_status") == "reset-or-duplicate":
                    book.invalidate()
                book.apply_delta(rec["msg"], received)
        elif rtype in ("gap_invalidated", "connected"):
            for b in books.values():
                b.invalidate()
            counts["events"] += 1
            continue
        else:
            continue
        counts["events"] += 1
        top = book.top()
        lv = TN.levels_if_valid(book)
        eng = None if lv is None else {"bid": float(lv[0, 0]), "bid_size": float(lv[0, 1]),
                                       "ask": float(lv[0, 2]), "ask_size": float(lv[0, 3])}
        if top is None and (eng is None or eng["bid"] <= 0 or eng["ask"] <= 0):
            counts["both_none"] += 1
            continue
        if top is None or eng is None or eng["bid"] <= 0 or eng["ask"] <= 0:
            counts["one_none"] += 1
            if len(counts["examples"]) < 5:
                counts["examples"].append({"ticker": ticker, "top": top, "engine": eng, "why": "one path has no top"})
            continue
        counts["compared"] += 1
        same = (abs(top["bid"] - eng["bid"]) < 1e-9 and abs(top["ask"] - eng["ask"]) < 1e-9
                and abs(top["bid_size"] - eng["bid_size"]) < 1e-9 and abs(top["ask_size"] - eng["ask_size"]) < 1e-9)
        if not same:
            counts["mismatch"] += 1
            if len(counts["examples"]) < 5:
                counts["examples"].append({"ticker": ticker, "top": top, "engine": eng})
    return counts


if __name__ == "__main__":
    import json
    p = Path(sys.argv[1])
    print(json.dumps(compare_recording(p), indent=1, default=str))
