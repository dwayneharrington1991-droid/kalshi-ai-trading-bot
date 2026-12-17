"""SHADOW PREVIEW ONLY of the proposed SMART SCALP Telegram formats. Renders text; never sends, never trades.

A probability or edge is printed only when the caller passes a VALIDATED estimate (validation dict with
status 'SUPPORTED' from a frozen prospective study). Otherwise the field reads 'NOT VALIDATED' and the action is
NO TRADE: the format never invents a target probability.
"""
from datetime import datetime, timezone
import math


def contract_percent(p):
    """Render a normalized contract price, keeping fractional exchange ticks."""
    if p is None or not math.isfinite(p) or not 0 <= p <= 1:
        return "—"
    return f"{p * 100:.4f}".rstrip("0").rstrip(".") + "%"


def money(x):
    return "—" if x is None else f"{'+' if x >= 0 else '-'}${abs(x):.2f}"


def hhmmss(iso):
    stamp = datetime.fromisoformat(iso)
    if stamp.utcoffset() is None:
        raise ValueError("signal expiry requires a timezone offset")
    return stamp.astimezone(timezone.utc).strftime("%H:%M:%S UTC")


def validated(v):
    return isinstance(v, dict) and v.get("status") == "SUPPORTED"


def buy_alert(market, side, ask, ask_size, exit_lo, exit_hi, window_s, max_risk, expires_at, validation):
    if not validated(validation) or ask is None:
        return "\n".join(["BTC SMART SCALP · PAPER / UNVALIDATED", f"MARKET: {market}", "ACTION: NO TRADE",
                          "Reason: no validated entry rule" if not validated(validation)
                          else "Reason: no executable ask"])
    return "\n".join([
        "BTC SMART SCALP", f"MARKET: {market}", f"ACTION: BUY {side} NOW",
        f"Kalshi {side} ask: {contract_percent(ask)} ({ask_size:g} shown)", f"Preferred entry: {contract_percent(ask)} or better",
        f"Potential exit: {contract_percent(exit_lo)}–{contract_percent(exit_hi)}",
        f"Expected window: {window_s[0] // 60 or window_s[0]}{'m' if window_s[0] >= 60 else 's'}–{window_s[1] // 60}m",
        f"Target probability: {validation['p_target']:.0%} (95% CI {validation['ci'][0]:.0%}–{validation['ci'][1]:.0%},"
        f" n={validation['n']} prospective)",
        f"Expected net edge: {money(validation['net_per_contract'])} per contract after fees",
        f"Maximum risk: {money(-max_risk)} per contract (hard stop)",
        f"Signal expiry: {hhmmss(expires_at)} (after that the price has usually moved)",
        "Manual trade only. Confirm your fill to start HOLD/EXIT tracking.",
    ])


def position_alert(market, side, entry, qty, bid, bid_size, action, reason, target, hold_estimate, risk_limit,
                   seconds_left, filled_exit=None, *, target_net=None, risk_net=None):
    executable = bid is not None and bid_size is not None and bid_size >= qty
    est = qty * (bid - entry) if executable else None
    lines = ["BTC SMART SCALP — POSITION", f"MARKET: {market}", f"ACTION: {action}",
             f"Your {side}: {qty:g} @ {contract_percent(entry)} (confirmed by you)",
             f"Executable bid now: {contract_percent(bid) if executable else '—'} ({'—' if bid_size is None else f'{bid_size:g}'} shown)",
             f"ESTIMATED P&L before fees: {money(est)}" + ("" if filled_exit is None
                                                           else f" · ACTUAL filled: {money(filled_exit)}")]
    if action == "HOLD":
        target_text = (f"Target net: {money(target_net)} after modeled fees" if target_net is not None
                       else f"Target: {contract_percent(target)}")
        lines += [target_text,
                  "Recovery estimate: " + (f"{hold_estimate['p_recover']:.0%} (validated)" if validated(hold_estimate)
                                           else "NOT VALIDATED — hard limits only"),
                  f"Why hold: {reason}"]
    else:
        lines += [f"Exit reason: {reason}"]
    risk_text = (f"Risk limit: {money(-risk_net)} net after modeled fees" if risk_net is not None
                 else f"Risk limit: exit at or below {contract_percent(risk_limit)}")
    lines += [risk_text, f"Time left: {seconds_left // 60}m {seconds_left % 60:02d}s"]
    return "\n".join(lines)


def final5_alert(market, forecast, probability, distance_usd, up_bid, up_ask, down_bid, down_ask, agreement,
                 data_age_s, validation, net_edge=None, *, remaining_s=300):
    trade = "NO TRADE" if net_edge is None or net_edge <= 0 or not validated(validation) else \
        f"EDGE {money(net_edge)} per contract after fees"
    estimate = "calibrated" if validated(validation) else "unvalidated"
    distance = "—" if distance_usd is None else f"{distance_usd:+,.0f} USD"
    age = "—" if data_age_s is None else f"{data_age_s:.1f} s"
    remaining_s = max(0, int(remaining_s))
    return "\n".join([
        "BTC FINAL 5-MINUTE OUTLOOK", f"MARKET: {market}",
        f"Official settlement forecast: {forecast}" + ("" if probability is None else f" ({probability:.0%} {estimate})"),
        f"Strike distance: {distance}", f"Remaining: {remaining_s // 60}m {remaining_s % 60:02d}s",
        f"Kalshi UP {contract_percent(up_bid)}/{contract_percent(up_ask)} · DOWN {contract_percent(down_bid)}/{contract_percent(down_ask)} (bid/ask)",
        f"Models: {agreement}", f"Data age: {age}",
        f"Validation: {validation.get('label', 'NOT VALIDATED') if isinstance(validation, dict) else 'NOT VALIDATED'}",
        f"Trade: {trade}", "This outlook is not a buy recommendation.",
    ])
