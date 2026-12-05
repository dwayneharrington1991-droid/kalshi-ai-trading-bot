"""In-process research forecast input for MASTER. No service, orders, or alerts."""
from bisect import bisect_right

import numpy as np

import research_contract_price as contract
import research_scalp as sc
import research_scalp_hazard as hazard
from research_scalp_adaptive_targets import fixed_bid
from research_scalp_execution_audit import fresh_quote_rows, opening_time, price


def prepare_market(market):
    """Prepare a chronological snapshot once; reuse it for both sides and all fitted models."""
    times = [sc.num(row.get("t"), 0, 900) for row in market["rows"]]
    if None in times or any(b <= a for a, b in zip(times, times[1:])):
        raise ValueError("duplicate or unordered quote times")
    return dict(market, rows=fresh_quote_rows(market["rows"])), times


def forecast_snapshot(market, times, decision, side, delay, books, cross, target_models, bid_models=None,
                      *, required_features=()):
    """Score cached receipt-time data with already fitted model callables.

    Pass the market and times returned by prepare_market. Target models are
    keyed by objective cents and use the adaptive replay's
    label, which includes independently observed missed entries as misses.
    Bid models map horizon seconds to quantile predictors for this delay.
    Model metadata and
    promotion remain outside this interface. Price levels are decimal dollars.
    """
    rows = market["rows"]
    opened = opening_time(market)
    index = bisect_right(times, decision) - 1
    result = {"schema": 1, "ticker": market["ticker"], "side": side,
              "asof_epoch": opened + decision, "reaction_delay_seconds": delay,
              "target_basis": "simulated_opportunity_including_verified_misses",
              "bid_basis": "conditional_on_observed_simulated_entry_and_bid",
              "status": "UNAVAILABLE", "targets": [], "future_bid_quantiles": {}}
    if side not in sc.SIDES or delay not in hazard.DELAYS or index < 0 or decision < 0:
        return result
    row = rows[index]
    bid, ask = price(row, side, decision), price(row, side, decision, entry=True)
    if bid is None or ask is None:
        return result
    result.update({"reference_bid": bid, "entry_ask_limit": ask,
                   "quote_receipt_epoch": opened + row["t"] - row["quote_age"]})
    horizons = tuple(h for h in hazard.HORIZONS if decision + h < 900)
    if not horizons:
        return result
    context = hazard.decision_input(market, rows, times, decision, index, side, bid, ask,
                                    books, cross, delay, opened)
    if context["full"] is None and bid_models:
        decision_values = contract.feature_map(market, rows, times, books, cross, decision, side, hazard.DEADLINE,
                                               delay, base={})
        context["full"] = context["base"] + contract.vector(decision_values)
    if required_features:
        flags = context["full"][len(context["base"]) + len(contract.INPUTS):] if context["full"] is not None else None
        missing = [name for name in required_features if flags is None or flags[contract.INPUTS.index(name)]]
        if missing:
            result["missing_features"] = missing
            return result
    # Target models fit a complete 300s forecast window with a competing stop.
    fee = sc.num(market.get("fee_multiplier"), 0, 10)
    if hazard.DEADLINE in horizons and fee is not None:
        for cents, model in sorted(target_models.items()):
            if sc.num(cents, 1) is None:
                raise ValueError("invalid target objective")
            if (exit_bid := fixed_bid(ask, fee, cents)) is not None:
                result["targets"].append({"objective_net_cents": cents, "exit_bid": exit_bid,
                                           "horizons": hazard.target_curve(model([context])[0], horizons)})
    # The contract-price model estimates a bid after the hold horizon from
    # simulated entry plus exit reaction, conditional on an observed fill/bid.
    bid_horizons = tuple(h for h in horizons if decision + h + 2 * (delay + sc.FILL_WINDOW_S) < 899)
    if bid_models and bid_horizons and context["full"] is not None:
        design = np.asarray([context["full"][len(context["base"]):]])
        for h in bid_horizons:
            models = bid_models.get(h)
            if not models or any(q not in models for q in contract.QUANTILES):
                continue
            design[0, contract.INPUTS.index("horizon_s")] = h
            quantiles = np.asarray([models[q](design)[0] for q in contract.QUANTILES])
            # Withhold crossed or invalid distributions rather than displaying them as supported quantiles.
            if np.isfinite(quantiles).all() and not np.any(np.diff(quantiles) < 0) and np.all((0 < quantiles) & (quantiles < 1)):
                result["future_bid_quantiles"][h] = dict(zip(contract.QUANTILES, map(float, quantiles)))
    if result["targets"] or result["future_bid_quantiles"]:
        result["status"] = "RESEARCH_ONLY"
    return result
