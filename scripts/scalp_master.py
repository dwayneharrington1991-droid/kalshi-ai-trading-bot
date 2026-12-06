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
import hashlib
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
# MASTER v0 (trained 2026-12-05 by scripts/research_master_v0.py on the registered dev cohort; Dec 3-4 protected rows
# excluded). Two SEPARATE heads: p_settle (contract settles $1) and p_hit5 (+5c after fees within 300 s). Validation
# (6 markets): settle head does not beat the market price; hit5 head beats the base rate mostly via time left; acting
# on it lost money. Recorded in SHADOW only for prospective scoring (2026-12-05 07:15Z - 2026-12-07 00:00Z).
# Oracle layout: the installer stages the artifact next to this file (scalp_code/scripts/master_v0.json); a repository
# checkout falls back to research_artifacts/master (Copilot f5a0906). The SHA pin applies to either location.
_MASTER_V0_CANDIDATES = (Path(__file__).resolve().parent / "master_v0.json",
                         Path(__file__).resolve().parents[1] / "research_artifacts" / "master" / "master_v0.json")
MASTER_V0_PATH = next((p for p in _MASTER_V0_CANDIDATES if p.is_file()), _MASTER_V0_CANDIDATES[0])
MASTER_V0_SHA = "886337290ca08d11896fe4a27a1792db0f98e362b672ac989b1f1315e3f56862"


def load_master_v0(path=MASTER_V0_PATH, sha=MASTER_V0_SHA):
    try:
        raw = Path(path).read_bytes().replace(b"\r\n", b"\n")
    except OSError:
        return None
    return json.loads(raw) if hashlib.sha256(raw).hexdigest() == sha else None


def _rlogit(p):
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def master_v0_score(model, side_row, secs_left):
    """{head: calibrated p} from one recorded contract side, or None if any input is missing (no imputation)."""
    if model is None:
        return None
    sc, ag, ask = side_row.get("scores") or {}, side_row.get("agreement") or {}, side_row.get("ask")
    if ask is None or not 0 < ask < 1 or any(sc.get(e) is None for e in ("tox", "chart2", "mom", "flow")):
        return None
    feats = {"l_tox": _rlogit(sc["tox"]), "l_chart2": _rlogit(sc["chart2"]), "l_mom": _rlogit(sc["mom"]),
             "l_flow": _rlogit(sc["flow"]), "mean_logit": ag.get("mean_logit", 0.0),
             "disagreement": ag.get("disagreement", 0.0), "unanimous": 1.0 if ag.get("unanimous") else 0.0,
             "secs_left": secs_left / 900, "l_ask": _rlogit(ask), "mom": (side_row.get("mom_cents") or 0) / 100,
             "flow60": side_row.get("flow60") or 0.0}
    out = {}
    for head, h in model["heads"].items():
        z = h["intercept"] + sum(c * feats[n] for c, n in zip(h["coef"], h["cols"]))
        z = h["cal"][0] * z + h["cal"][1]
        out[head] = round(1 / (1 + math.exp(-max(-30.0, min(30.0, z)))), 4)
    return out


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


def _canonical(*names):
    """SHA-256 of these sibling source files with LF line endings (same on Windows and Linux)."""
    h = hashlib.sha256()
    for name in names:
        try:
            raw = (Path(__file__).resolve().parent / name).read_bytes().replace(b"\r\n", b"\n")
            h.update(hashlib.sha256(raw).digest())
        except OSError:
            return None
    return h.hexdigest()


def engine_versions():
    """Exact identity of what produced each recorded score (for MASTER v1 registration): the pinned artifact digest the
    scanner loads fail-closed, or the digest of the transform code. None when the identity cannot be established."""
    try:
        import scalp_opportunity as so
        tox, chart2 = f"xex-tox:{so.MODEL_SHA}", f"xex-chart2:{so.CHART2_SHA}"
    except Exception:                                  # noqa: BLE001 - identity unknown -> recorded as unknown
        tox = chart2 = None
    mom, flow = _canonical("scalp_master.py", "smart_scalp_service.py"), _canonical("scalp_master.py")
    return {"tox": tox, "chart2": chart2, "mom": mom and f"mom:{mom}", "flow": flow and f"flow:{flow}"}


class MasterShadow:
    def __init__(self, path=PATH):
        self.path, self.last_slot, self.lock = Path(path), None, threading.Lock()
        self.rows_written = 0
        self.master_v0 = load_master_v0()
        self.versions = engine_versions()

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
               "secs_left": round(market["closes"] - ts, 1), "quote_fresh": quote_fresh, "sides": {},
               # provenance (additive, 2026-12-06): engine identities, and the local receipt time of the Kalshi quote
               # (REST order book: no exchange event time exists, so none is recorded)
               "versions": self.versions,
               "quote_received_at": (round(market["opens"] + row["quote_t"], 3)
                                     if quote_fresh and isinstance(row.get("quote_t"), (int, float)) else None)}
        for side, sg, bid_k, ask_k in (("UP", 1, "ub", "ua"), ("DOWN", -1, "db", "da")):
            bid, ask = ((row or {}).get(bid_k), (row or {}).get(ask_k)) if quote_fresh else (None, None)
            kal = (bid + ask) / 2 if bid is not None and ask is not None else None
            m = (mom or {}).get(side) if quote_fresh else None
            scores = {"tox": _probability(tox.get(side)) if tox_ok else None,
                      "chart2": _probability(ch.get(side)) if ch_ok else None,
                      "mom": _probability(mom_score(m)),
                      "flow": None if flow is None else 0.5 + 0.5 * max(-1.0, min(1.0, sg * flow))}
            bsz, asz = ((row or {}).get(bid_k + "s"), (row or {}).get(ask_k + "s")) if quote_fresh else (None, None)
            out["sides"][side] = {"bid": bid, "ask": ask, "bid_size": bsz, "ask_size": asz, "kalshi_mid": kal, "mom_cents": m,
                                  "engine_received_at": {k: (None if v is None else round(ts, 3)) for k, v in scores.items()},
                                  "flow60": None if flow is None else round(sg * flow, 4),
                                  "scores": {k: (None if v is None else round(v, 4)) for k, v in scores.items()},
                                  "agreement": agreement(scores)}
            if quote_fresh:
                out["sides"][side]["master_v0"] = master_v0_score(self.master_v0, out["sides"][side], out["secs_left"])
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
                "master_v0": "SHADOW INFERENCE (not validated)" if self.master_v0 else "MODEL UNAVAILABLE",
                "label": "SHADOW · master decision layer · records independent engine outputs + disagreement · "
                         "no decisions, no alerts"}
