"""SLEDGEHAMMER 1 research panel for the 8770 dashboard (expandable section; never Telegram).

Builds one row per engine (MASTER, A-K) from values the service already has. Honest by construction:
  * a prediction is shown only where a live model actually produces one; otherwise WAIT / COLLECTING /
    TRAINING / UNAVAILABLE with the reason;
  * targets are kept apart: CONTRACT PRICE (executable bid in 300 s), SETTLEMENT, PROFITABLE SCALP;
  * market prices are labelled market-implied, never AI confidence; no engine is calibrated yet, so confidence
    reads 'not calibrated' until a calibration study supports a number.
Research scoreboard: correct / incorrect / pending / accuracy / evaluated / simulated net, per engine and per target,
from the append-only shadow ledgers (never rewritten). WAIT is never counted.
"""

PRICE, SETTLE, SCALP = "contract price ↑ within 300 s", "settlement (final outcome)", "profitable 5-min scalp after fees"


def _call(p_by_side, floor, ok):
    if not ok or not p_by_side:
        return "WAIT", None
    best = max(("UP", "DOWN"), key=lambda s: p_by_side.get(s) or 0)
    p = p_by_side.get(best)
    return (f"BUY {best}" if p is not None and p >= floor else "WAIT"), p


def _score(summary, target):
    s = summary or {}
    scored, wins = s.get("scored") or 0, s.get("wins") or 0
    return {"target": target, "correct": wins, "incorrect": scored - wins,
            "pending": max(0, (s.get("signals") or 0) - (s.get("closed") or 0)),
            "unscored": s.get("unscored") or 0, "evaluated": scored,
            "accuracy": round(wins / scored, 3) if scored else None,
            "simulated_net": s.get("net_total"), "coverage": None}


def safe_build(*args):
    """Never raises: a panel problem must not stop the service (2026-12-02 20:46Z crash)."""
    try:
        return build(*args)
    except Exception as exc:  # noqa: BLE001
        return {"engines": [], "scoreboard": {}, "status": "UNAVAILABLE", "error": type(exc).__name__,
                "label": "research panel unavailable"}


def build(now_iso, tox, chart, master_row, intel, flip, final5, market_open):
    tox, chart, intel, flip = tox or {}, chart or {}, intel or {}, flip or {}
    rows = []

    def row(code, name, status, prediction, target, horizon, detail, confidence="not calibrated", at=None):
        rows.append({"engine": code, "name": name, "status": status, "prediction": prediction, "target": target,
                     "horizon": horizon, "confidence": confidence, "time": at, "detail": detail})

    # MASTER: records independent engine outputs; no validated combination yet -> no prediction
    agree = None
    if master_row:
        a = ((master_row.get("sides") or {}).get("UP") or {}).get("agreement") or {}
        if a.get("n"):
            agree = f"{a.get('up_votes', 0)} of {a['n']} live engines lean UP, {a.get('down_votes', 0)} DOWN"
    row("MASTER", "Master AI", "COLLECTING", "—", PRICE, "120–300 s",
        (agree or "waiting for engine outputs") + " · combination not validated yet (ablation after ~2 days)")

    ch_call, ch_p = _call(chart.get("p_bid_rise"), chart.get("call_above") or 0.70, chart.get("status") == "SCANNING")
    row("A", "Chart intelligence", "TESTING" if chart.get("status") == "SCANNING" else (chart.get("status") or "UNAVAILABLE"),
        ch_call, PRICE, "300 s", f"chart model P(bid rises) UP {(chart.get('p_bid_rise') or {}).get('UP')} / DOWN "
        f"{(chart.get('p_bid_rise') or {}).get('DOWN')} · call at ≥ {chart.get('call_above')}", at=now_iso)

    tx_call, tx_p = _call(tox.get("p_bid_rise"), tox.get("call_above") or 1.0, tox.get("status") == "SCANNING")
    flow = []
    for v, x in (intel.get("venues") or {}).items():
        e = ((x.get("executed") or {}).get("60s") or {}).get("one_sided")
        if e is not None:
            flow.append(f"{v} 60 s {'buying' if e > 0 else 'selling'} {abs(e):.0%}")
    row("B", "Buying / selling pressure", "TESTING" if tox.get("status") == "SCANNING" else (tox.get("status") or "UNAVAILABLE"),
        tx_call, PRICE, "300 s", "; ".join(flow) or "executed flow unavailable", at=now_iso)

    row("C", "Advanced Transformers", "COLLECTING", "UNAVAILABLE", PRICE, "—",
        "10-level order-book history collecting since 2026-12-02 19:08Z; DeepLOB / TLOB / LiT / LOBERT training after ~3 days")
    row("D", "Forecasting intelligence", "UNAVAILABLE", "UNAVAILABLE", PRICE, "—",
        "Chronos-Bolt, Chronos-2, TimesFM 2.5, TiRex tested zero-shot: no added accuracy; trained models in research")
    def n_open(v):            # SCANNING view: list of open entries; DATA STALE view: a count
        o = v.get("open")
        return len(o) if isinstance(o, list) else (o if isinstance(o, int) else 0)
    n = n_open(tox) + n_open(chart)
    row("E", "Contract-price targets", "TESTING", f"{n} open shadow scalp(s)" if n else "WAIT", SCALP, "5 min",
        "BUY/SELL from the frozen target table; independent-trade held-out: 40% target hit, -12.6c/trade (n=15) — "
        "experimental, not profitable so far", at=now_iso)
    row("F", "Market reversals", "COLLECTING", "UNAVAILABLE", PRICE, "—",
        "derivatives (funding, open interest, liquidations) collecting; reversal features research only")
    row("G", "Confidence & uncertainty", "TESTING", "—", "calibration of the engines", "—",
        f"live shadow scalps profitable: chart {chart.get('wins', 0)}/{chart.get('scored', 0)}, pressure "
        f"{tox.get('wins', 0)}/{tox.get('scored', 0)} — not calibrated")
    row("H", "Settlement prediction", "TESTING", final5 or "WAIT", SETTLE, "to close",
        "FINAL 5 MIN call (Kalshi-price rule); its accuracy is on the seven-day scoreboard")
    row("I", "Cross-exchange intelligence", "COLLECTING", "UNAVAILABLE", PRICE, "—",
        "OKX / Bitstamp / Binance.US trades collecting since 19:45Z; Coinbase + Kraken lead Kalshi by 1–2 s (too fast to trade manually)")
    row("J", "Anticipatory intelligence", "UNAVAILABLE", "UNAVAILABLE", PRICE, "—", "research only: no live model with added accuracy")
    if flip.get("active") and flip.get("status") == "SHADOW":
        k_detail = (f"trailing {flip.get('trailing')} ask {flip.get('trailing_ask')} · market-implied flip "
                    f"{round((flip.get('kalshi_implied_flip') or 0) * 100)}% (market price, not AI)")
        k_status = "TESTING"
    else:
        k_detail, k_status = "active in the final 2 minutes only", "WAIT"
    row("K", "Last-minute FLIP", k_status, "WAIT", SETTLE, "final 120 s",
        k_detail + " · no flip model beats the Kalshi price yet", confidence="not calibrated", at=now_iso if k_status == "TESTING" else None)

    board = {"A": _score(chart, SCALP), "B": _score(tox, SCALP),
             "MASTER": {"target": PRICE, "correct": 0, "incorrect": 0, "pending": 0, "evaluated": 0, "accuracy": None,
                        "simulated_net": None, "coverage": None, "note": "no predictions until validated"}}
    return {"engines": rows, "scoreboard": board, "market_open": bool(market_open),
            "label": "RESEARCH · not validated · dashboard only · no Telegram · manual trading only"}
