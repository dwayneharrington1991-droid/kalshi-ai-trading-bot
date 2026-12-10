"""Evaluate a sealed, prospective SCALP3-PT paired execution export once.

This reader accepts recorded S1/PT3 pairs only. It never reads Oracle or
changes a strategy. The caller preserves the exported cohort and report.
"""
import argparse
from datetime import datetime
import json
import math

import research_scalp as sc
import research_scalp2 as stats

MIN_MARKETS = 300
DELAYS = (3, 5, 10, 15)
PRIMARY = "registered"


def timestamp(value):
    dt = datetime.fromisoformat(value)
    if dt.utcoffset() is None:
        raise ValueError("prospective timestamps require UTC offsets")
    return dt.timestamp()


def cohort(export):
    installed = timestamp(export["arm_installed_at"])
    first = timestamp(export["first_open"])
    if not installed < first <= installed + 900 or first % 900:
        raise ValueError("cohort must start at the first full opening after arm installation")
    if installed <= timestamp("2026-11-30T04:35:00+00:00"):
        raise ValueError("study must use data after its preregistration")
    markets, seen = [], set()
    for i, market in enumerate(export["markets"]):
        opened = timestamp(market["opens_at"])
        ticker = market["ticker"]
        if not ticker.startswith("KXBTC15M-") or ticker in seen or opened != first + 900 * i:
            raise ValueError("missing, duplicate, or out-of-order prospective market")
        seen.add(ticker)
        if market.get("complete") is not True:
            break
        if type(market.get("data_defect")) is not bool:
            raise ValueError("prospective completeness and defect flags are required")
        if not market["data_defect"]:
            markets.append(market)
            if len(markets) == MIN_MARKETS:
                break
    return markets


def net(exit_record, entry, side, multiplier, earliest, signal_delay, outcome):
    if not isinstance(exit_record, dict):
        return None
    if exit_record.get("settled") is True:
        return sc.settle_net(outcome, side, entry, multiplier)
    trigger, received, bid, size = (exit_record.get(k) for k in ("trigger_at", "received_at", "bid", "size"))
    if (sc.num(trigger, earliest, sc.LAST_EXIT_S) is None or sc.num(received, trigger + signal_delay, 900) is None
            or received >= 900 or sc.num(bid, .000001, .999999) is None or sc.num(size, 1) is None):
        raise ValueError("exit lacks timely executable bid evidence")
    return sc.exit_net(bid, entry, multiplier)


def arm_metrics(totals, signals, wins, missed_exits):
    """Use the same chronological markets for per-signal risk and conditional fill results."""
    per_signal, ci = stats.boot_ci(list(zip(totals, signals)))
    balance = peak = drawdown = 0
    for total in totals:
        balance += total
        peak = max(peak, balance)
        drawdown = max(drawdown, peak - balance)
    return {"net_per_signal": per_signal, "net_per_signal_ci95": ci, "wins": wins,
            "missed_exits": missed_exits, "market_close_max_drawdown": drawdown}


def evaluate(export):
    markets = cohort(export)
    if len(markets) < MIN_MARKETS:
        return {"status": "INSUFFICIENT_PROSPECTIVE_MARKETS", "qualifying_markets": len(markets),
                "required": MIN_MARKETS}
    sections = {}
    for run in (PRIMARY, *(str(delay) for delay in DELAYS)):
        totals, sizes, regimes = [], [], {}
        pairs = fills = misses = unresolved = pt_wins = s1_wins = pt_missed = s1_missed = 0
        for market in markets:
            # Each row uses the same confirmed simulated entry for both exit arms.
            rows = market["scenarios"][run]
            ids = {r["signal_id"] for r in rows}
            if len(ids) != len(rows):
                raise ValueError("duplicate paired signal identifier")
            if run != PRIMARY and ids != {r["signal_id"] for r in market["scenarios"][PRIMARY]}:
                raise ValueError("human-delay replay must contain the same signal cohort")
            pt_sum = s1_sum = count = 0
            multiplier = sc.num(market.get("fee_multiplier"), 0, 10)
            if multiplier is None:
                raise ValueError("verified fee multiplier required")
            for pair in rows:
                pairs += 1
                if pair.get("missed") is True:
                    misses += 1
                    continue
                fills += 1
                side = pair["side"]
                entry, signal = pair["entry"], pair["signal_at"]
                received, limit = pair["entry_received_at"], pair["limit"]
                if run == PRIMARY:
                    delay = sc.LATENCY_S
                else:
                    notification_delay = sc.num(pair.get("notification_delay_s"), 0, 60)
                    if notification_delay is None:
                        raise ValueError("human-delay replay needs the measured notification delay")
                    delay = int(run) + notification_delay
                if (side not in sc.SIDES or sc.num(entry, .000001, .999999) is None
                        or sc.num(signal, sc.FIRST_DECISION_S, sc.LAST_DECISION_S) is None
                        or sc.num(received, signal + delay, signal + delay + sc.FILL_WINDOW_S) is None
                        or sc.num(limit, entry, 1) is None or sc.num(pair.get("ask_size"), 1) is None
                        or not math.isfinite(received) or received >= 900):
                    raise ValueError("entry lacks timely executable ask evidence")
                pt = net(pair.get("pt_exit"), entry, side, multiplier, received, delay, market.get("outcome"))
                s1 = net(pair.get("s1_exit"), entry, side, multiplier, received, delay, market.get("outcome"))
                if pt is None or s1 is None:
                    unresolved += 1
                    continue
                pt_sum += pt
                s1_sum += s1
                count += 1
                pt_wins += pt > 0
                s1_wins += s1 > 0
                pt_missed += pair["pt_exit"].get("settled") is True
                s1_missed += pair["s1_exit"].get("settled") is True
            totals.append((pt_sum, s1_sum, count))
            sizes.append(len(rows))
            regime = market.get("predeclared_regime")
            if isinstance(regime, str) and regime:
                regimes.setdefault(regime, []).append((pt_sum, s1_sum, count))
        section = {"signals": pairs, "fills": fills, "missed": misses, "unresolved": unresolved,
                   "fill_probability": fills / pairs if pairs else None}
        if unresolved or not any(n for _, _, n in totals):
            section.update(status="INCOMPLETE_EXECUTION_EVIDENCE")
        else:
            pt, ci = stats.boot_ci([(a, n) for a, _, n in totals])
            s1, _ = stats.boot_ci([(b, n) for _, b, n in totals])
            delta, delta_ci = stats.boot_ci([(a - b, n) for a, b, n in totals])
            section.update(status="EVALUATED", pt_net_per_trade=pt, pt_ci95=ci,
                           s1_net_per_trade=s1, paired_difference=delta, paired_ci95=delta_ci,
                           pt=arm_metrics([a for a, _, _ in totals], sizes, pt_wins, pt_missed),
                           s1=arm_metrics([b for _, b, _ in totals], sizes, s1_wins, s1_missed))
            for arm, wins, missed in (("pt", pt_wins, pt_missed), ("s1", s1_wins, s1_missed)):
                section[arm]["win_rate"] = wins / fills
                section[arm]["missed_exit_probability"] = missed / fills
            section["predeclared_regimes"] = {
                regime: {"markets": len(rows), "closed_pairs": sum(n for _, _, n in rows),
                         "paired_difference": stats.boot_ci([(a - b, n) for a, b, n in rows])[0]}
                for regime, rows in regimes.items()
            }
        sections[run] = section
    registered = sections[PRIMARY]
    supported = registered["status"] == "EVALUATED" and registered["pt_ci95"][0] > 0 and registered["paired_difference"] > 0
    return {"status": ("SUPPORTED" if supported else "NOT_SUPPORTED")
            if registered["status"] == "EVALUATED" else registered["status"],
            "qualifying_markets": len(markets), "scenarios": sections}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", required=True)
    parser.add_argument("--out", required=True, help="new output file; refuses to replace an existing result")
    args = parser.parse_args()
    with open(args.export, encoding="utf-8") as handle:
        result = evaluate(json.load(handle))
    with open(args.out, "x", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
