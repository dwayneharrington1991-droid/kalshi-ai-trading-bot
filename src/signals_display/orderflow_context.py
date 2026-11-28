"""Order-flow context for Telegram and point-in-time feature snapshots for AI B / AI C research (stdlib only).

Reads the order-book collector's ~/dual-ai-alerts/orderbook_latest.json. This is CONTEXT, never a prediction:
it never changes a locked call. A venue counts only if its book is LIVE and the snapshot is fresh; otherwise the
line says UNAVAILABLE / STALE instead of guessing.
"""
import json
import time
from pathlib import Path

LATEST = Path.home() / "dual-ai-alerts" / "orderbook_latest.json"
MAX_AGE_S = 5.0
NAMES = {"coinbase": "Coinbase", "kraken": "Kraken"}


def load(path=LATEST, now=None):
    try:
        d = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None
    now = now or time.time()
    if now - float(d.get("generated_at") or 0) > MAX_AGE_S:
        return None
    return d


WINDOW = "60s"            # the one rolling window used in Telegram
PRESSURE_IMBALANCE = 0.2  # (buy - sell) / (buy + sell) at or beyond +-0.2 counts as one side dominating


def volume(data, window=WINDOW, venues=tuple(NAMES)):
    """Executed (aggressor-side) BTC volume in one rolling window, summed over the venues whose trade capture
    covers the whole window. Venues are separate streams with their own trade ids, so nothing is counted twice.
    A venue that is disconnected, still filling the window, or reported by an older collector is listed as
    missing instead of being treated as zero."""
    used, missing, buy, sell, trades = [], [], 0.0, 0.0, 0
    for key in venues:
        t = ((((data or {}).get("venues") or {}).get(key) or {}).get("trades") or {}).get(window) or {}
        b, s_, n = t.get("buy_btc"), t.get("sell_btc"), t.get("trades")
        if (t.get("coverage") == "COMPLETE" and all(type(x) in (int, float) and x >= 0 for x in (b, s_))
                and b == b and s_ == s_):
            used.append(NAMES[key]); buy += b; sell += s_; trades += n if type(n) is int else 0
        else:
            missing.append(NAMES[key])
    if not used:
        return {"status": "UNAVAILABLE", "window": window, "venues": [], "missing": missing, "label": "UNAVAILABLE"}
    total = buy + sell
    imbalance = round((buy - sell) / total, 9) if total else None   # rounded so 1.2 vs 0.8 is exactly +0.2
    label = ("QUIET" if not total else "BUY PRESSURE" if imbalance >= PRESSURE_IMBALANCE
             else "SELL PRESSURE" if imbalance <= -PRESSURE_IMBALANCE else "MIXED")
    return {"status": "PARTIAL" if missing else "COMPLETE", "window": window, "venues": used, "missing": missing,
            "buy_btc": buy, "sell_btc": sell, "net_btc": buy - sell, "trades": trades, "imbalance": imbalance,
            "buy_pct": 100 * buy / total if total else None, "label": label}


EXPLAIN = {"BUY PRESSURE": "buyers more aggressive", "SELL PRESSURE": "sellers more aggressive",
           "MIXED": "neither side dominant", "QUIET": "no trades"}


def line(data, window=WINDOW):
    """One Telegram line of executed-volume context, e.g.
    'ORDER FLOW (60s, Coinbase+Kraken; context, not a prediction): BUY 0.715 BTC | SELL 1.460 BTC |
     NET -0.745 BTC | SELL PRESSURE (sellers more aggressive)'."""
    v = volume(data, window)
    if v["status"] == "UNAVAILABLE":
        why = "collector data stale or missing" if not data else "trade feeds incomplete"
        return f"ORDER FLOW ({window}; context, not a prediction): UNAVAILABLE — {why}"
    text = (f"ORDER FLOW ({window}, {'+'.join(v['venues'])}; context, not a prediction): "
            f"BUY {v['buy_btc']:.3f} BTC | SELL {v['sell_btc']:.3f} BTC | NET {v['net_btc']:+.3f} BTC | "
            f"{v['label']} ({EXPLAIN[v['label']]})")
    if v["missing"]:
        text += f" | PARTIAL: {'+'.join(v['missing'])} unavailable"
    return text.replace("NET -", "NET −")


def features(data, decision_ts=None):
    """Compact point-in-time feature snapshot (only venues LIVE at the snapshot), for later chronological research.
    Every value was already received when the collector wrote its latest second (no future data)."""
    if not data:
        return None
    out = {"snapshot_at": data.get("generated_at"), "decision_ts": decision_ts, "venues": {}}
    for key in NAMES:
        v = (data.get("venues") or {}).get(key) or {}
        if v.get("status") != "LIVE":
            out["venues"][key] = {"status": v.get("status") or "MISSING"}
            continue
        walls = v.get("walls") or []
        bw = max((w for w in walls if w["side"] == "bid"), key=lambda w: w["size_btc"], default=None)
        aw = max((w for w in walls if w["side"] == "ask"), key=lambda w: w["size_btc"], default=None)
        bands = v.get("bands") or {}
        tr = v.get("trades") or {}
        out["venues"][key] = {
            "status": "LIVE", "event_age_s": v.get("age_s"), "mid": v.get("mid"), "spread_bps": v.get("spread_bps"),
            "imb_005": (bands.get("0.05%") or {}).get("imbalance"), "imb_010": (bands.get("0.10%") or {}).get("imbalance"),
            "imb_025": (bands.get("0.25%") or {}).get("imbalance"), "imb_050": (bands.get("0.50%") or {}).get("imbalance"),
            "bid_025": (bands.get("0.25%") or {}).get("bid_btc"), "ask_025": (bands.get("0.25%") or {}).get("ask_btc"),
            "bid_wall_btc": bw and bw["size_btc"], "bid_wall_dist_pct": bw and bw["distance_pct"],
            "ask_wall_btc": aw and aw["size_btc"], "ask_wall_dist_pct": aw and aw["distance_pct"],
            "wall_events": len(v.get("wall_events") or []),
            "cvd_btc": v.get("cvd_btc"),
            **{f"buy_{w}": (tr.get(w) or {}).get("buy_btc") for w in ("1s", "5s", "15s", "60s", "300s")},
            **{f"sell_{w}": (tr.get(w) or {}).get("sell_btc") for w in ("1s", "5s", "15s", "60s", "300s")},
            **{f"trade_cov_{w}": (tr.get(w) or {}).get("coverage") for w in ("1s", "5s", "15s", "60s", "300s")},
            **{f"large_{w}": (tr.get(w) or {}).get("large_trades") for w in ("60s", "300s")},
            **{f"trades_{w}": (tr.get(w) or {}).get("trades") for w in ("15s", "60s")},
            "pressure": (v.get("pressure") or {}).get("label")}
    return out
