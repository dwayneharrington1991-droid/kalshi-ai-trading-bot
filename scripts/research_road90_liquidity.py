"""Liquidity model: fills consume ONLY the observed size at each price level. Research only; no order.

BUY YES (entry): walks YES asks from the best (lowest) price up to the limit. YES ask at price 1-p equals the NO bid
at p, so asks = {round(1-p,4): size for p, size in book.no.items()}.
SELL YES (exit): walks YES bids from the best (highest) price down to the limit: bids = book.yes.
Each level is consumed at most up to its observed size. Nothing is assumed to exist beyond what the book recorded.
Outcome: filled quantity, average price, PARTIAL (0 < filled < qty) or MISSED (filled == 0), and the levels used.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Fill:
    qty: float
    filled: float = 0.0
    cost: float = 0.0
    levels: list = field(default_factory=list)

    @property
    def avg_px(self):
        return self.cost / self.filled if self.filled > 0 else None

    @property
    def status(self):
        if self.filled <= 0:
            return "MISSED"
        if self.filled + 1e-9 < self.qty:
            return "PARTIAL"
        return "FULL"


def _walk(levels: list, qty: float) -> Fill:
    f = Fill(qty=qty)
    for px, size in levels:
        if f.filled >= qty - 1e-12:
            break
        take = min(size, qty - f.filled)
        if take <= 0:
            continue
        f.filled += take
        f.cost += take * px
        f.levels.append((px, take))
    return f


def buy_yes(book, qty: float, limit: float) -> Fill:
    asks = sorted(((round(1 - p, 4), s) for p, s in book.no.items() if round(1 - p, 4) <= limit + 1e-9),
                  key=lambda x: x[0])
    return _walk(asks, qty)


def sell_yes(book, qty: float, limit: float) -> Fill:
    bids = sorted(((p, s) for p, s in book.yes.items() if p >= limit - 1e-9), key=lambda x: -x[0])
    return _walk(bids, qty)
