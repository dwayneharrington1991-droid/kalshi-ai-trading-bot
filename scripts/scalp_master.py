"""Master AI decision layer — SHADOW recorder (research only; no alerts, no orders, no effect on any signal).

Every 30 s of each market (the research grid) it records, per contract, the INDEPENDENT engine outputs that are
live in 8770, plus agreement/disagreement measures, to an append-only JSONL file. Nothing is combined into a
decision here: offline scripts (research_master.py) label these rows with the executable bid direction at
120/180/240/300 s and test, prospectively, whether combinations, agreement filters or calibrated blends beat
each engine alone (ablation), before anything may become a signal.
Kalshi quote and momentum fields are omitted unless the caller confirms the quote is fresh.

Engines recorded (each a probability-like score toward that contract's bid rising, or None if unavailable):
  tox      frozen XEX-TOX p (executed one-sided pressure)                     — Engine B/I
  chart2   frozen XEX-CHART2 p (VWAP, ATR x momentum, efficiency, range, CVD) — Engine A
  mom      Kalshi 120 s bid momentum (cents) — the research baseline          — Engine A/BASE
  kalshi   contract mid (market-implied settlement probability)              — Engine K reference
  flow30   Coinbase/Kraken executed imbalance last 60 s toward the contract (collector)  — Engine I
"""
import json
import math
import threading
import time
from pathlib import Path

GRID_S = 30.0
PATH = Path.home() / "dual-ai-alerts" / "scalp" / "master_shadow.jsonl"
MAX_BYTES = 200 * 1024 * 1024          # hard cap; stop recording beyond it (≈ 1–2 MB/day expected)
FLOW_WINDOW_S = 60.0
MIN_FLOW_COVERAGE_S = FLOW_WINDOW_S * 0.5


def _logit(p):
    p = min(0.999, max(0.001, p))
    return math.log(p / (1 - p))


def _probability(value):
    return value if type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1 else None


def agreement(scores):
    """scores: {engine: p in (0,1)} (None skipped). Votes = sign(p - 0.5); disagreement = std of logits."""
    ps = {k: value for k, v in scores.items() if (value := _probability(v)) is not None}
    if not ps:
        return {"n": 0}
    votes = [1 if v > 0.5 else -1 if v < 0.5 else 0 for v in ps.values()]
    lg = [_logit(v) for v in ps.values()]
    mean = sum(lg) / len(lg)
    return {"n": len(ps), "up_votes": votes.count(1), "down_votes": votes.count(-1),
            "unanimous": len(ps) >= 2 and (votes.count(1) == len(ps) or votes.count(-1) == len(ps)),
            "mean_logit": round(mean, 4),
            "disagreement": round((sum((x - mean) ** 2 for x in lg) / len(lg)) ** 0.5, 4)}


def mom_score(cents):
    """Momentum as a probability-like score for agreement only (monotone; 12 c -> ~0.73). Not calibrated."""
    return None if cents is None else 1 / (1 + math.exp(-cents / 12.0))


class MasterShadow:
    def __init__(self, path=PATH):
        self.path, self.last_slot, self.lock = Path(path), None, threading.Lock()
        self.rows_written = 0

    def due(self, ts, market):
        if market is None:
            return False
        slot = (market["ticker"], int((ts - market["opens"]) // GRID_S))
        return slot != self.last_slot and (ts - market["opens"]) >= GRID_S

    def record(self, ts, market, row, quote_fresh, tox_view, chart_view, mom, intel):
        if not self.due(ts, market):
            return None
        self.last_slot = (market["ticker"], int((ts - market["opens"]) // GRID_S))
        quote_fresh = bool(quote_fresh and row is not None)
        try:
            if self.path.exists() and self.path.stat().st_size > MAX_BYTES:
                return None
        except OSError:
            return None
        tox = (tox_view or {}).get("p_bid_rise") or {}
        ch = (chart_view or {}).get("p_bid_rise") or {}
        tox_ok = (tox_view or {}).get("status") == "SCANNING"
        ch_ok = (chart_view or {}).get("status") == "SCANNING"
        venues = (intel or {}).get("venues") or {}
        flows = []
        for v in ("coinbase", "kraken"):
            x = ((venues.get(v) or {}).get("executed") or {}).get("60s") or {}
            one_sided, covered = x.get("one_sided"), x.get("covered_s")
            if ((venues.get(v) or {}).get("status") == "LIVE"
                    and type(one_sided) in (int, float) and math.isfinite(one_sided)
                    and -1 <= one_sided <= 1
                    and type(covered) in (int, float) and math.isfinite(covered)
                    and MIN_FLOW_COVERAGE_S <= covered <= FLOW_WINDOW_S):
                flows.append(one_sided)
        flow = sum(flows) / len(flows) if flows else None
        out = {"ts": round(ts, 3), "ticker": market["ticker"], "t": round(ts - market["opens"], 1),
               "secs_left": round(market["closes"] - ts, 1), "quote_fresh": quote_fresh, "sides": {}}
        for side, sg, bid_k, ask_k in (("UP", 1, "ub", "ua"), ("DOWN", -1, "db", "da")):
            bid, ask = ((row or {}).get(bid_k), (row or {}).get(ask_k)) if quote_fresh else (None, None)
            kal = (bid + ask) / 2 if bid is not None and ask is not None else None
            m = (mom or {}).get(side) if quote_fresh else None
            scores = {"tox": _probability(tox.get(side)) if tox_ok else None,
                      "chart2": _probability(ch.get(side)) if ch_ok else None,
                      "mom": _probability(mom_score(m)),
                      "flow": None if flow is None else 0.5 + 0.5 * max(-1.0, min(1.0, sg * flow))}
            out["sides"][side] = {"bid": bid, "ask": ask, "kalshi_mid": kal, "mom_cents": m,
                                  "flow60": None if flow is None else round(sg * flow, 4),
                                  "scores": {k: (None if v is None else round(v, 4)) for k, v in scores.items()},
                                  "agreement": agreement(scores)}
        line = json.dumps(out, separators=(",", ":"))
        with self.lock:
            try:
                with open(self.path, "a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
                self.rows_written += 1
            except OSError:
                return None
        return out

    def summary(self):
        return {"status": "RECORDING", "rows_written_since_start": self.rows_written, "grid_s": GRID_S,
                "label": "SHADOW · master decision layer · records independent engine outputs + disagreement · "
                         "no decisions, no alerts"}
