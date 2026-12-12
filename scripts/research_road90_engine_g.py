"""Engine G adapter: a Platt-calibrated probability from the scanner ledger (research only).

Pairing and outcome proxy mirror research_scanner_calibration.py exactly: a signal's p_rise is paired with its exit
by signal_id; the outcome is net after both fees > 0 (the module's proxy, not "bid rose").
The calibrated probability is a two-parameter Platt fit on logit(p_raw), fitted on the scored pairs in the ledger.
MIN_SCORED is a chosen gate (not validated): below it the adapter abstains rather than fit a slope on too few rows.
The output is a calibrated probability of the proxy outcome, never a call.
"""
from __future__ import annotations

import json
import math
import sqlite3
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_engine_interface as I  # noqa: E402

MIN_SCORED = 200
HORIZON_S = 300
VERSION = "scanner-ledger-platt/proxy-net-after-fees"


def pairs(db: sqlite3.Connection, book: str, signal_kind: str, exit_kind: str) -> list:
    sig = {i: (json.loads(d or "{}").get("p_rise"), px, tk) for i, px, tk, d in db.execute(
        "SELECT id, price, ticker, detail FROM events WHERE book=? AND kind=?", (book, signal_kind))}
    rows = []
    for px, net, d in db.execute("SELECT price, net, detail FROM events WHERE book=? AND kind=?", (book, exit_kind)):
        sid = json.loads(d or "{}").get("signal_id")
        if sid in sig and net is not None and sig[sid][0] is not None:
            rows.append({"p": float(sig[sid][0]), "entry": sig[sid][1], "exit": px, "net": float(net), "ticker": sig[sid][2]})
    return rows


def _logit(p):
    p = np.clip(np.asarray(p, dtype=float), 1e-4, 1 - 1e-4)
    return np.log(p / (1 - p))


def fit_platt(p_raw, y, iters: int = 2000, lr: float = 0.05):
    x = _logit(p_raw)
    y = np.asarray(y, dtype=float)
    a, b = 1.0, 0.0
    for _ in range(iters):
        q = 1 / (1 + np.exp(-(a * x + b)))
        g = q - y
        a -= lr * float(np.mean(g * x))
        b -= lr * float(np.mean(g))
    return a, b


def calibrate(p_raw: float, a: float, b: float) -> float:
    return float(1 / (1 + math.exp(-(a * float(_logit([p_raw])[0]) + b))))


def emit(db: sqlite3.Connection, book: str, signal_kind: str, exit_kind: str, p_raw: float, market_ticker: str,
         side: str, decision_t: float, emitted_at: float, newest_signal_t: float) -> I.EngineOutput:
    rows = pairs(db, book, signal_kind, exit_kind)
    common = dict(engine_id="G", engine_version=f"{VERSION}/{book}", model_digest=None, market_ticker=market_ticker,
                  side=side, decision_t=decision_t, emitted_at=emitted_at,
                  input_receipts={"scanner_signal": newest_signal_t}, horizon_s=HORIZON_S)
    if len(rows) < MIN_SCORED:
        return I.make(**common, probability=None, abstain=True, abstain_reason="insufficient_calibration_sample")
    a, b = fit_platt([r["p"] for r in rows], [r["net"] > 0 for r in rows])
    return I.make(**common, probability=calibrate(p_raw, a, b))
