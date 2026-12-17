"""Unified FLIP WARNING schema (DEVELOPMENT ONLY; research-only; no delivery).

One message format for all price ranges. Required fields:
  side                  "YES" or "NO"
  current_price         executable price of the side, 0 < p < 1 (dollars, e.g. 0.42)
  executable_size       contracts executable at that price, > 0
  window_s              final window the warning belongs to: 120 or 60
  reversal_condition    the named rule that fired (non-empty text, >= 10 chars)
Refuses (raises SchemaError) when any field is missing, of the wrong type, or out of range. Nothing is defaulted.
Every record carries research_only=True, alert=False, order=False.
"""
from __future__ import annotations

ALLOWED_WINDOWS = (120, 60)
REQUIRED = ("side", "current_price", "executable_size", "window_s", "reversal_condition")
LABEL = "RESEARCH ONLY - NOT A TRADE INSTRUCTION"


class SchemaError(ValueError):
    pass


def build(fields: dict) -> dict:
    missing = [k for k in REQUIRED if fields.get(k) is None]
    if missing:
        raise SchemaError(f"missing required fields: {missing}")
    side = fields["side"]
    if side not in ("YES", "NO"):
        raise SchemaError("side must be YES or NO")
    try:
        price = float(fields["current_price"])
        size = float(fields["executable_size"])
    except (TypeError, ValueError):
        raise SchemaError("price and size must be numbers")
    if not (0.0 < price < 1.0):
        raise SchemaError("current_price must satisfy 0 < p < 1")
    if not (size > 0):
        raise SchemaError("executable_size must be > 0")
    window = fields["window_s"]
    if isinstance(window, bool) or window not in ALLOWED_WINDOWS:
        raise SchemaError("window_s must be 120 or 60")
    cond = fields["reversal_condition"]
    if not isinstance(cond, str) or len(cond.strip()) < 10:
        raise SchemaError("reversal_condition must name the rule that fired (>= 10 chars)")
    return {"schema": "road90-flip-warning/1", "label": LABEL, "side": side,
            "current_price": round(price, 6), "executable_size": size, "window_s": window,
            "reversal_condition": cond.strip(), "research_only": True, "alert": False, "order": False}


def format_text(rec: dict) -> str:
    from scalp_alert_preview import contract_percent

    return (f"{rec['label']} | FLIP WARNING {rec['window_s']}s | {rec['side']} at "
            f"{contract_percent(rec['current_price'])} | executable {rec['executable_size']:g} | rule: {rec['reversal_condition']}")
