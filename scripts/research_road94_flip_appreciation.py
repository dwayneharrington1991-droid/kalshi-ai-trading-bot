"""Receipt-clock label for price appreciation independent of settlement or a prior reversal."""
from __future__ import annotations

from bisect import bisect_left

from research_road94_selective import Row
from research_road94_selective_kalshi import PROCESSING
from research_scalp import exit_net
from research_scalp_execution_audit import ARRIVAL_WINDOW, first_order_quote, price

TARGET = "KXBTC15M_EXECUTABLE_PRE_ONSET_APPRECIATION"


def economic_target(ask, target, multiplier, slippage):
    paid, received = ask + slippage, target - slippage
    return 0 < ask <= .70 and 0 < paid < received < 1 and exit_net(received, paid, multiplier) > 0


def classify_appreciation(sample, tape, times, target, delay, slippage):
    """Classify a frozen price target with a separate onset and delayed entry/exit."""
    t = sample.t
    arrival = t + PROCESSING + delay
    horizon = t + sample.horizon
    entry = first_order_quote(tape, times, sample.side, arrival, min(arrival + ARRIVAL_WINDOW, horizon), entry=True)
    entered = None if entry is None else entry[0]
    paid = None if entry is None else entry[1] + slippage
    retained_entry = int(entry[1] <= sample.ask + 1e-9) if entry is not None else None
    movement = min(.005, (target - sample.bid) / 10)
    onset = next((p.observed for p in sample.future if p.bid >= sample.bid + movement), None)
    lead = None if onset is None else onset - max(arrival, entered if entered is not None else arrival)
    timely = None if onset is None and not sample.future else int(lead is not None and lead >= 10)
    raw = adverse = retained = eta = net = None
    if retained_entry == 0:
        net = 0.
    entry_bid = price(tape[bisect_left(times, entered)], sample.side, entered) if entered is not None else None
    if retained_entry == 1 and sample.future and entry_bid is not None:
        # The initial spread is charged in net return. It is not an adverse price movement.
        stop_bid = entry_bid - max(.005, min(.05, paid / 2))
        follow = [p for p in sample.future if p.observed > entered]
        wall = next((p for p in follow if p.bid >= target + slippage or p.bid <= stop_bid), None)
        raw = int(wall is not None and wall.bid >= target + slippage)
        adverse = int(wall is not None and not raw)
        if wall:
            after = wall.observed + delay
            sale = first_order_quote(tape, times, sample.side, after, min(after + ARRIVAL_WINDOW, horizon))
            if sale is not None and sale[1] > slippage:
                sold_at, exit_bid = sale
                intervening = any(wall.observed <= p.observed <= sold_at and p.bid <= stop_bid for p in follow)
                retained = int(raw and not intervening and exit_bid - slippage >= target - 1e-9)
                net = exit_net(exit_bid - slippage, paid, sample.fee_multiplier)
                eta = sold_at - t if retained else None
        elif follow and follow[-1].bid > slippage:
            retained = 0
            net = exit_net(follow[-1].bid - slippage, paid, sample.fee_multiplier)
    return Row(sample.market, sample.opened, t, sample.side, sample.features, target,
               (retained_entry, raw, timely, retained), adverse, eta, net, lead)
