"""Dry-run formatter for research-only SCALP CALL and SELL WATCH messages (TESTING).

Formats text only. It never sends, never touches Telegram or Oracle, and never shows a target price as a
probability. Inputs must be observed executable prices; missing inputs raise instead of being filled.
"""
from __future__ import annotations

from scalp_alert_preview import contract_percent


def _cents(p: float) -> int:
    return round(p * 100)


def _need(**kw):
    missing = [k for k, v in kw.items() if v is None]
    if missing:
        raise ValueError(f"alert refused, missing inputs: {missing}")


def scalp_call(*, time_label, side, entry, target, probability, window, fee_cents_round_trip) -> str:
    _need(time_label=time_label, side=side, entry=entry, target=target, window=window)
    if side not in ("UP", "DOWN"):
        raise ValueError("side must be UP or DOWN")
    gross = _cents(target) - _cents(entry)
    net = gross - fee_cents_round_trip
    ret = round(100.0 * (target - entry) / entry, 1)
    return (
        "SCALP CALL — TESTING\n\n"
        f"Time: {time_label} | {side}\n"
        f"Buy-in: {contract_percent(entry)}\n"
        f"Exit target: {contract_percent(target)}\n"
        f"Potential profit: {gross:+d}¢ gross, {net:+d}¢ after estimated fees per contract\n"
        f"Potential return: {ret:+.1f}% gross\n"
        f"Estimated sell window: {window[0]}–{window[1]} minutes\n"
        "Research only. Not an order or an actionable BUY instruction."
    )


def sell_watch(*, time_label, side, entry, current_bid, status, fee_cents_round_trip) -> str:
    _need(time_label=time_label, side=side, entry=entry, current_bid=current_bid, status=status)
    gross = _cents(current_bid) - _cents(entry)
    ret = round(100.0 * (current_bid - entry) / entry, 1)
    return (
        "SELL WATCH — TESTING\n\n"
        f"Time: {time_label} | {side}\n"
        f"Original entry: {contract_percent(entry)}\n"
        f"Current executable bid: {contract_percent(current_bid)}\n"
        f"Potential profit: {gross:+d}¢ gross, {gross - fee_cents_round_trip:+d}¢ after estimated fees per contract\n"
        f"Potential return: {ret:+.1f}% gross\n"
        f"Status: {status}\n"
        "Research only."
    )
