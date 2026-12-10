"""Research-only executed pressure, price divergence, and displayed-liquidity features."""
from collections import defaultdict
from math import log

from research_scalp import num

VENUES = ("coinbase", "kraken")
WINDOW_SECONDS = 15


class CausalPressure:
    """Use complete receipt-time buckets and independent displayed-book observations."""

    def __init__(self, flow, book):
        self.flow, self.book = defaultdict(dict), defaultdict(dict)
        for rows, target in ((flow, self.flow), (book, self.book)):
            for row in rows:
                venue, second = row["venue"], row["ts"]
                if (venue not in VENUES or type(second) is not int or second in target[venue]):
                    raise ValueError("ambiguous venue or duplicate receipt bucket")
                target[venue][second] = row

    def _flow_window(self, venue, lo, hi):
        records = [self.flow[venue].get(t) for t in range(lo, hi)]
        if any(row is None for row in records):
            return None
        if None in {row.get("segment") for row in records} or len({row["segment"] for row in records}) != 1:
            return None
        buys = [num(row.get("buy_btc"), 0) for row in records]
        sells = [num(row.get("sell_btc"), 0) for row in records]
        if None in buys or None in sells:
            return None
        total = sum(buys) + sum(sells)
        # Observed zero volume is legitimate. Acceleration compares normalized
        # executed pressure only when each window has a nonzero denominator.
        return (records[0]["segment"], sum(buys) - sum(sells), total)

    def _book_at(self, venue, second):
        for stamp in range(second, second - 3, -1):
            row = self.book[venue].get(stamp)
            if row is not None and row.get("status") == "LIVE":
                bid, ask, mid = (num(row.get(k), 0) for k in ("displayed_bid_btc", "displayed_ask_btc", "mid"))
                receipt = num(row.get("received_at"), second - 2, second)
                if None not in (mid, bid, ask, receipt) and mid > 0 and bid + ask > 0:
                    return mid, bid, ask
        return None

    def at(self, cutoff, side):
        if type(cutoff) is not int or side not in ("UP", "DOWN"):
            raise ValueError("explicit whole-second cutoff and contract side required")
        sign = 1 if side == "UP" else -1
        values, movement, book_ending = {}, {}, {}
        for venue in VENUES:
            prior = self._flow_window(venue, cutoff - 2 * WINDOW_SECONDS, cutoff - WINDOW_SECONDS)
            recent = self._flow_window(venue, cutoff - WINDOW_SECONDS, cutoff)
            if prior is not None and recent is not None and prior[0] == recent[0]:
                values[f"{venue}_executed_net_btc"] = sign * recent[1]
                values[f"{venue}_executed_volume_btc"] = recent[2]
                if prior[2] and recent[2]:
                    values[f"{venue}_pressure_acceleration"] = sign * (recent[1] / recent[2] - prior[1] / prior[2])
            older = self._book_at(venue, cutoff - WINDOW_SECONDS)
            current = self._book_at(venue, cutoff)
            if older is None or current is None:
                continue
            change = sign * 1e4 * log(current[0] / older[0])
            movement[venue] = change
            book_ending[venue] = current[0]
            values[f"{venue}_oriented_move_bps"] = change
            def imbalance(book):
                return (book[1] - book[2]) / (book[1] + book[2])
            values[f"{venue}_displayed_imbalance_change"] = sign * (imbalance(current) - imbalance(older))
            values[f"{venue}_displayed_withdrawal_btc"] = max(0., older[1] - current[1]) + max(0., older[2] - current[2])
            if f"{venue}_executed_net_btc" in values:
                net = values[f"{venue}_executed_net_btc"]
                values[f"{venue}_executed_move_disagreement"] = float((net > 0 > change) or (net < 0 < change))
        if len(movement) == 2:
            values["cross_venue_move_disagreement_bps"] = movement["coinbase"] - movement["kraken"]
            values["cross_venue_mid_dislocation_bps"] = sign * 1e4 * log(book_ending["coinbase"] / book_ending["kraken"])
        return values
