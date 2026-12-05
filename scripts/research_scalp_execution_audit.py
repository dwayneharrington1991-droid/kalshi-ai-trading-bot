"""Development-only executable replay of the unchanged Engine E target table."""
import argparse
from bisect import bisect_left, bisect_right
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import statistics

import research_scalp as sc
from research_scalp3_tpx import markets
from research_xex import cluster_ci
from scalp_targets import CLOSE_GUARD_S, MIN_LEFT, TABLE_SHA, WINDOW_S, load_table, target_for

DEV_START = "2026-12-02T00:00:00+00:00"
PROTECTED_START = "2026-12-02T03:30:00+00:00"
DELAYS = (3, 5, 10, 15)
POLICIES = ("fixed_time", "target_table", "target_with_stop", "target_with_reversal", "target_with_deterioration")
GRID, MAX_AGE, ARRIVAL_WINDOW = 10, 5, 5


def price(row, side, t, *, entry=False, after=None):
    observed = sc.num(row.get("t"), 0, 899.999999)
    age = sc.num(row.get("quote_age"), 0, MAX_AGE)
    if observed is None or age is None or not 0 <= observed - age <= observed <= t:
        return None
    if t - (observed - age) > MAX_AGE or (after is not None and observed - age < after):
        return None
    ask_key, ask_size, bid_key, bid_size = sc.SIDES[side]
    bid = sc.num(row.get(bid_key), .0001, .9999)
    ask = sc.num(row.get(ask_key), .0001, .9999)
    if bid is not None and ask is not None and bid > ask:
        return None
    return ((ask if entry else bid)
            if sc.num(row.get(ask_size if entry else bid_size), 1) is not None else None)


def fresh_quote_rows(rows):
    return [row if sc.num(row.get("quote_age"), 0, MAX_AGE) is not None and row["quote_age"] <= row["t"]
            else dict(row, **dict.fromkeys(sc.QUOTE_COLS)) for row in rows]


def first_order_quote(rows, times, side, earliest, latest, *, entry=False):
    """First independently received order-arrival snapshot within the fill window."""
    for i in range(bisect_left(times, earliest), bisect_right(times, latest)):
        t = times[i]
        if (value := price(rows[i], side, t, entry=entry, after=earliest)) is not None:
            return t, value
    return None


def execute_exit(rows, times, side, filled, paid, target, deadline, multiplier, delay, policy,
                 *, confirm_deterioration=None):
    reason, trigger = "WINDOW_ENDED", deadline
    best, worst = None, None
    underwater_since, last_receipt = None, filled
    for i in range(bisect_right(times, filled), bisect_right(times, deadline)):
        t = times[i]
        bid = price(rows[i], side, t)
        if bid is None:
            continue
        net = sc.exit_net(bid, paid, multiplier)
        best = net if best is None else max(best, net)
        worst = net if worst is None else min(worst, net)
        if policy != "fixed_time" and bid >= target - 1e-9:
            reason, trigger = "TARGET", t
            break
        if policy == "target_with_stop" and net <= -.10 + 1e-9:
            reason, trigger = "STOP", t
            break
        if policy == "target_with_reversal" and bid < paid:
            prior = bisect_right(times, t - 15, hi=i) - 1
            if prior >= 0:
                old = price(rows[prior], side, t - 15)
                if old is not None and old - bid >= .04 - 1e-9:
                    reason, trigger = "REVERSAL", t
                    break
        if policy == "target_with_deterioration":
            receipt = t - rows[i]["quote_age"]
            if receipt <= last_receipt:
                continue
            if receipt - last_receipt > MAX_AGE:
                underwater_since = None
            last_receipt = receipt
            if net >= 0 or best - net < .05 - 1e-9:
                underwater_since = None
            elif underwater_since is None:
                underwater_since = receipt
            elif receipt - underwater_since >= 5 and (confirm_deterioration is None or confirm_deterioration(i)):
                reason, trigger = "DETERIORATION", t
                break
    arrival = trigger + delay
    sold = first_order_quote(rows, times, side, arrival, min(arrival + ARRIVAL_WINDOW, 899.999))
    entry_cost = paid + sc.fee(paid, 1, multiplier)
    record = {"reason": reason, "trigger_at": trigger, "mfe_before_trigger": best,
              "mae_before_trigger": worst, "entry_cost": entry_cost}
    if sold is None:
        return dict(record, exit_at=900.0, net=None, target_executed=False)
    exit_at, bid = sold
    gross = bid - paid
    cost = sc.fee(paid, 1, multiplier) + sc.fee(bid, 1, multiplier)
    return dict(record, exit_at=exit_at, bid=bid, gross=gross, fees=cost, net=round(gross - cost, 10),
                target_executed=bid >= target - 1e-9)


def replay(market, model, delay, policy):
    if delay not in DELAYS or policy not in POLICIES:
        raise ValueError("unregistered delay or exit rule")
    rows = market["rows"]
    times = [sc.num(row.get("t"), 0, 900) for row in rows]
    if None in times or any(a >= b for a, b in zip(times, times[1:])):
        raise ValueError(f"invalid or duplicated timestamps in {market['ticker']}")
    multiplier = sc.num(market.get("fee_multiplier"), 0, 10)
    if multiplier is None:
        raise ValueError(f"unverified fees in {market['ticker']}")
    trades, counts, busy_until = [], Counter(), -1
    for decision in range(30, int(900 - MIN_LEFT) + 1, GRID):
        slot = bisect_right(times, decision) - 1
        if slot < 0:
            continue
        for side in sc.SIDES:  # same tie-break as the deployed Engine E target table
            ask = price(rows[slot], side, decision, entry=True)
            if (target := target_for(model, ask, 900 - decision)) is None:
                continue
            counts["eligible_quotes"] += 1
            if decision <= busy_until:
                counts["overlap_prevented"] += 1
                continue
            counts["signals"] += 1
            arrival = decision + delay
            busy_until = arrival + ARRIVAL_WINDOW
            fill = first_order_quote(rows, times, side, arrival, busy_until, entry=True)
            if fill is None or fill[1] > ask + 1e-9:
                counts["missed_entries"] += 1
                continue
            filled, paid = fill
            stop = min(decision + WINDOW_S, 900 - CLOSE_GUARD_S)
            trade = execute_exit(rows, times, side, filled, paid, target, stop, multiplier, delay, policy)
            trades.append(dict(trade, side=side, decision=decision, decision_ask=ask, filled_at=filled,
                               paid=paid, target=target))
            busy_until = trade["exit_at"]
    return counts, trades


def net_bounds(trades):
    low = sum(t["net"] if t["net"] is not None else -t["entry_cost"] for t in trades)
    return low, low + sum(t["net"] is None for t in trades)


def trade_breakdown(trades, group):
    buckets = {}
    for trade in trades:
        buckets.setdefault(group(trade), []).append(trade)
    return {
        key: {"fills": len(items), "unresolved": sum(t["net"] is None for t in items),
              "net_bounds": net_bounds(items),
              "resolved_loss": sum(t["net"] for t in items if t["net"] is not None and t["net"] < 0)}
        for key, items in sorted(buckets.items())
    }


def summarize(results):
    counts = Counter()
    trades = []
    lower_by_market = {}
    for ticker, (market_counts, market_trades) in results:
        counts.update(market_counts)
        trades.extend(market_trades)
        lower_by_market[ticker] = (
            net_bounds(market_trades)[0],
            market_counts["signals"],
        )
    resolved = [t for t in trades if t["net"] is not None]
    wins = [t["net"] for t in resolved if t["net"] > 0]
    losses = [t["net"] for t in resolved if t["net"] < 0]
    def mean(values):
        return statistics.mean(values) if values else None
    n = counts["signals"]
    lower = sum(x[0] for x in lower_by_market.values())
    unknown = len(trades) - len(resolved)
    running = peak = drawdown = 0
    for t in trades:
        running += t["net"] if t["net"] is not None else -t["entry_cost"]
        peak = max(peak, running)
        drawdown = max(drawdown, peak - running)
    return {
        **{k: counts[k] for k in ("eligible_quotes", "signals", "overlap_prevented", "missed_entries")},
        "resolved": len(resolved), "unresolved_exits": unknown,
        "coverage_of_eligible_side_quotes": n / counts["eligible_quotes"] if counts["eligible_quotes"] else None,
        "target_hit_after_delay": sum(t["target_executed"] for t in resolved) / len(resolved) if resolved else None,
        "target_touches_lost_or_unresolved": sum(t["reason"] == "TARGET" and not t["target_executed"] for t in trades),
        "win_rate_resolved": len(wins) / len(resolved) if resolved else None,
        "average_win": mean(wins), "average_loss": mean(losses),
        "average_minutes_held_resolved": mean([(t["exit_at"] - t["filled_at"]) / 60 for t in resolved]),
        "average_entry_quote_change": mean([t["paid"] - t["decision_ask"] for t in trades]),
        "average_entry_delay_seconds": mean([t["filled_at"] - t["decision"] for t in trades]),
        "mean_mfe_before_trigger": mean([t["mfe_before_trigger"] for t in trades if t["mfe_before_trigger"] is not None]),
        "mean_mae_before_trigger": mean([t["mae_before_trigger"] for t in trades if t["mae_before_trigger"] is not None]),
        "resolved_gross": sum(t["gross"] for t in resolved), "resolved_fees": sum(t["fees"] for t in resolved),
        "resolved_net": sum(t["net"] for t in resolved),
        "net_per_signal": lower / n if n and not unknown else None,
        "net_per_signal_bounds": [lower / n, (lower + unknown) / n] if n else None,
        "full_loss_imputed_net_ci95_markets": cluster_ci(lower_by_market),
        "full_loss_imputed_max_drawdown": drawdown,
        "by_exit_trigger": trade_breakdown(trades, lambda t: t["reason"]),
        "by_contract_side": trade_breakdown(trades, lambda t: t["side"]),
        "by_entry_market_phase": trade_breakdown(trades, lambda t: str(int(t["decision"] // 180) * 3) + "m"),
        "by_entry_price_quartile": trade_breakdown(trades, lambda t: str(int(t["paid"] * 4) * 25) + "c"),
    }


def matched_entries(data, baseline, delay, policy):
    """Isolate exit-rule effects on the baseline's exact entries.

    Use this attribution view separately from the sequential portfolio replay;
    counterfactual exits do not release any extra entries in this view.
    """
    paired = {}
    lower, upper = {}, {}
    for market, (_, entries) in zip(data, baseline):
        if not entries:
            continue
        rows = market["rows"]
        times = [row["t"] for row in rows]
        exits = [
            execute_exit(rows, times, entry["side"], entry["filled_at"], entry["paid"], entry["target"],
                         min(entry["decision"] + WINDOW_S, 900 - CLOSE_GUARD_S),
                         market["fee_multiplier"], delay, policy)
            for entry in entries
        ]
        ticker = market["ticker"]
        old_low, old_high = net_bounds(entries)
        new_low, new_high = net_bounds(exits)
        if policy == "target_table":
            lower[ticker] = upper[ticker] = (0.0, len(entries))
        else:
            low = high = 0
            for entry, exit_ in zip(entries, exits):
                if entry["net"] is None and exit_["net"] is None:
                    continue  # Both paths still hold the same contract at close.
                entry_range, exit_range = net_bounds([entry]), net_bounds([exit_])
                low += exit_range[0] - entry_range[1]
                high += exit_range[1] - entry_range[0]
            lower[ticker], upper[ticker] = (low, len(entries)), (high, len(entries))
        if old_low == old_high and new_low == new_high:
            paired[ticker] = (new_low - old_low, len(entries))
    count = sum(v[1] for v in lower.values())
    return {
        "baseline_fills": count,
        "matched_markets": len(lower),
        "fully_resolved_markets": len(paired),
        "after_fee_delta_per_entry_bounds": [
            sum(v[0] for v in side.values()) / count if count else None for side in (lower, upper)
        ],
        "lower_bound_ci95_markets": cluster_ci(lower),
        "resolved_only_delta_ci95_markets": cluster_ci(paired),
    }


def evaluate(data, model, delay):
    variants = {policy: [replay(m, model, delay, policy) for m in data] for policy in POLICIES}
    report = {}
    for policy, outcomes in variants.items():
        paired, worst_case_delta, best_case_delta = {}, {}, {}
        for m, (_, base), (_, challenger) in zip(data, variants["target_table"], outcomes):
            base_low, base_high = net_bounds(base)
            challenger_low, challenger_high = net_bounds(challenger)
            ticker = m["ticker"]
            if policy == "target_table":
                # This is the same position path, including any unobserved fills.
                worst_case_delta[ticker] = best_case_delta[ticker] = (0.0, 1)
            else:
                worst_case_delta[ticker] = (challenger_low - base_high, 1)
                best_case_delta[ticker] = (challenger_high - base_low, 1)
            if base_low == base_high and challenger_low == challenger_high:
                paired[ticker] = (challenger_low - base_low, 1)
        report[policy] = summarize(zip((m["ticker"] for m in data), outcomes))
        report[policy]["matched_markets_without_unresolved_exits"] = len(paired)
        report[policy]["resolved_only_net_delta_per_market_ci95"] = cluster_ci(paired)
        report[policy]["all_market_net_delta_per_market_bounds"] = [
            statistics.mean(v[0] for v in side.values()) if side else None
            for side in (worst_case_delta, best_case_delta)
        ]
        report[policy]["all_market_lower_delta_ci95"] = cluster_ci(worst_case_delta)
        report[policy]["matched_entry_attribution"] = matched_entries(data, variants["target_table"], delay, policy)
    return report


def opening_time(market):
    opened = datetime.fromisoformat(market["opens_at"])
    if opened.utcoffset() is None or opened.timestamp() % 900:
        raise ValueError(f"invalid market opening timestamp for {market['ticker']}")
    return opened.timestamp()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kalshi", nargs="+", required=True, help="existing gzip market-path exports (read only)")
    parser.add_argument("--table", type=Path, default=Path(__file__).resolve().parents[1] /
                        "research_artifacts/hznp/target_table_v1.json")
    args = parser.parse_args()
    model = load_table(args.table)
    if model is None:
        parser.error("frozen target table checksum mismatch")
    begin, end = sc.epoch(DEV_START), sc.epoch(PROTECTED_START)
    data = sorted((m for m in markets(args.kalshi, DEV_START, PROTECTED_START)
                   if begin <= opening_time(m) <= end - 900),
                  key=opening_time)
    if not data:
        parser.error("no eligible development markets")
    if len({m["ticker"] for m in data}) != len(data) or any(
        opening_time(b) - opening_time(a) < 900 for a, b in zip(data, data[1:])
    ):
        parser.error("overlapping or repeated market exports")
    print(json.dumps({"study": "independent target table execution audit", "development": [DEV_START, PROTECTED_START],
                      "model_sha256": TABLE_SHA, "independent_markets": len(data),
                      "delay_results": {d: evaluate(data, model, d) for d in DELAYS}}, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
