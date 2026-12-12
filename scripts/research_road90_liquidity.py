"""Liquidity model: fills consume ONLY the observed size at each price level. Research only; no order.

BUY YES (entry): walks YES asks from the best (lowest) price up to the limit. YES ask at price 1-p equals the NO bid
at p, so asks = {round(1-p,4): size for p, size in book.no.items()}.
SELL YES (exit): walks YES bids from the best (highest) price down to the limit: bids = book.yes.
Each level is consumed at most up to its observed size. Nothing is assumed to exist beyond what the book recorded.
Outcome: filled quantity, average price, PARTIAL (0 < filled < qty) or MISSED (filled == 0), and the levels used.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal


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
    requested = Decimal(str(qty))
    total_filled = Decimal(0)
    total_cost = Decimal(0)
    fills = []
    for px, size in levels:
        remaining = requested - total_filled
        if remaining <= 0:
            break
        take = min(Decimal(str(size)), remaining)
        if take <= 0:
            continue
        total_filled += take
        total_cost += take * Decimal(str(px))
        fills.append((px, float(take)))
    # Preserve the existing report interface while keeping book walking exact.
    return Fill(qty=qty, filled=float(total_filled), cost=float(total_cost), levels=fills)


def buy_yes(book, qty: float, limit: float) -> Fill:
    asks = sorted(((round(1 - p, 4), s) for p, s in book.no.items() if round(1 - p, 4) <= limit + 1e-9),
                  key=lambda x: x[0])
    return _walk(asks, qty)


def sell_yes(book, qty: float, limit: float) -> Fill:
    bids = sorted(((p, s) for p, s in book.yes.items() if p >= limit - 1e-9), key=lambda x: -x[0])
    return _walk(bids, qty)


# ---- slippage (ASSUMPTION, stated in every output) ----
SLIPPAGE_ASSUMPTION = ("The execution price equals the observed book walk at the recorded sizes. The order does not move "
                       "the market, no adverse selection, no queue position, no latency. Any real execution may be worse.")


def slippage(book, qty: float, side: str, limit: float) -> dict:
    """Slippage in cents versus the top of book, from the observed walk. side is 'buy' (YES) or 'sell' (YES)."""
    if side == "buy":
        top = min(round(1 - p, 4) for p in book.no) if book.no else None
        f = buy_yes(book, qty, limit)
        sign = 1
    elif side == "sell":
        top = max(book.yes) if book.yes else None
        f = sell_yes(book, qty, limit)
        sign = -1
    else:
        raise ValueError("side must be buy or sell")
    if top is None or f.avg_px is None:
        return {"status": f.status, "filled": f.filled, "slippage_c": None, "assumption": SLIPPAGE_ASSUMPTION}
    # buy: paying above the top is adverse; sell: receiving below the top is adverse. Positive = adverse.
    adverse = sign * (f.avg_px - top)
    return {"status": f.status, "filled": f.filled, "top": top, "avg_px": f.avg_px,
            "slippage_c": round(adverse * 100, 4), "assumption": SLIPPAGE_ASSUMPTION}
