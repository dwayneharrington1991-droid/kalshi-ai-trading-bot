"""Accuracy and profitability scoreboards (R90-130). DEVELOPMENT ONLY. Reads ledger rows; never edits them.

- accuracy_board(rows): per (horizon_s, price cohort) hit rate and Brier score on rows that have an outcome.
  Below MIN_N resolved rows a cell reports insufficient and NO rate.
- hypothetical_pnl(rows, entry_price, contracts): HYPOTHETICAL per-trade P&L at a given entry, with the repository's
  fee formula (UNVERIFIED against the official schedule). Always labelled hypothetical; never realized P&L.
Real scoring of recorded predictions is AWAITING DATA; these functions are exercised on synthetic rows only.
"""
from __future__ import annotations

import math

MIN_N = 100
COHORTS = ((0.35, 0.45), (0.45, 0.55), (0.55, 0.65), (0.65, 0.75))


def _cohort(p):
    for lo, hi in COHORTS:
        if lo <= p < hi:
            return f"{lo:.2f}-{hi:.2f}"
    return "outside"


def accuracy_board(rows: list) -> list:
    cells: dict = {}
    for r in rows:
        if r.get("outcome") not in ("reversal", "none") or r.get("probability") is None:
            continue
        key = (r["horizon_s"], _cohort(r["probability"]))
        cells.setdefault(key, []).append(r)
    out = []
    for (h, c), rs in sorted(cells.items()):
        n = len(rs)
        if n < MIN_N:
            out.append({"horizon_s": h, "cohort": c, "n": n, "status": "insufficient"})
            continue
        hits = [1.0 if r["outcome"] == "reversal" else 0.0 for r in rs]
        ps = [r["probability"] for r in rs]
        brier = sum((p - y) ** 2 for p, y in zip(ps, hits)) / n
        out.append({"horizon_s": h, "cohort": c, "n": n, "status": "ok",
                    "observed_rate": sum(hits) / n, "brier": brier})
    return out


def _fee_cents(contracts: float, price: float) -> int:
    # Repository formula, UNVERIFIED against the official fee schedule.
    return math.ceil(0.07 * contracts * price * (1 - price) * 100)


def hypothetical_pnl(rows: list, entry_price: float, contracts: float) -> dict:
    won = lost = 0
    pnl_cents = 0.0
    for r in rows:
        if r.get("outcome") not in ("reversal", "none"):
            continue
        win = r["outcome"] == "reversal"
        gross = (1.0 - entry_price) * 100 * contracts if win else -entry_price * 100 * contracts
        pnl_cents += gross - _fee_cents(contracts, entry_price)
        won += int(win)
        lost += int(not win)
    n = won + lost
    if n < MIN_N:
        return {"label": "HYPOTHETICAL", "status": "insufficient", "n": n}
    return {"label": "HYPOTHETICAL (not realized; fee formula unverified)", "status": "ok", "n": n,
            "hypothetical_pnl_dollars": pnl_cents / 100.0}
