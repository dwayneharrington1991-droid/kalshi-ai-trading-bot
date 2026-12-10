"""BIDSHADOW-1: live SHADOW inference of Codex's anchored 120 s executable-bid quantile artifact (PR #9, c39c3bf).

Research price forecast only: NOT a BUY strategy, never feeds Telegram, decisions or the target scalper.
Artifact: private, checksum-pinned numeric JSON kept OUTSIDE the release tree at scalp/models/ (installs never touch it);
absent / oversized / wrong digest / malformed -> the recorder stays DISABLED. No numpy or research imports, so the
quote loop pays only a dictionary lookup (parity with scalp_shadow_artifact.bid_predictor is a regression test).

Label mirrors research_contract_price.execution_outcome at delay 5 s / horizon 120 s:
  decision every 30 s of market time with a fresh, size-qualified bid and ask (bid <= ask);
  entry = first quote RECEIVED in [d+5, d+10] whose ask (size >= 1) <= the decision ask, else 'missed_entry';
  outcome = first quote RECEIVED in [entry+125, entry+130] with bid size >= 1, else 'unobserved'.
Registered prospective study: see docs/SLEDGEHAMMER1_STATUS.md (BIDSHADOW-1); the artifact and this code are frozen.
"""
import hashlib
import json
import math
import threading
from pathlib import Path

ARTIFACT_SHA = "e06c599630daed8cbe4253b8dace26387e835f0f698aafb0cbc21504916514a5"
HOME = Path.home() / "dual-ai-alerts" / "scalp"
ARTIFACT_PATH = HOME / "models" / "anchored-bid-120s-shadow.json"
OUT_PATH = HOME / "bid_shadow.jsonl"
MAX_ARTIFACT_BYTES = 512 * 1024
MAX_OUT_BYTES = 200 * 1024 * 1024
STEP_S, DELAY_S, HORIZON_S, FILL_WINDOW_S, CLOSE_S = 30.0, 5.0, 120, 5.0, 899.0
QUANTILES = ("0.1", "0.5", "0.9")
SIDES = {"UP": ("ua", "uas", "ub", "ubs"), "DOWN": ("da", "das", "db", "dbs")}


def _num(x, lo, hi=math.inf):
    return float(x) if type(x) in (int, float) and math.isfinite(x) and lo <= x <= hi else None


def bid_bucket(bid, ask):
    """Same rule as research_contract_price.bid_bucket."""
    return f"{min(4, int(bid * 5))}|{int(ask - bid > .03 + 1e-9)}"


def load(path=ARTIFACT_PATH, sha=ARTIFACT_SHA):
    """{quantile: (fallback, buckets)} for the 120 s horizon, or None (recorder disabled)."""
    try:
        path = Path(path)
        if path.is_symlink() or not path.is_file():
            return None
        raw = path.read_bytes()
        if len(raw) > MAX_ARTIFACT_BYTES or hashlib.sha256(raw).hexdigest() != sha:
            return None
        art = json.loads(raw)
        if (art.get("schema") != "sledgehammer.shadow.v1" or art.get("mode") != "shadow_only" or art.get("delay") != 5
                or art.get("targets") != {} or set(art.get("bids", {})) != {str(HORIZON_S)}):
            return None
        allowed = {f"{i}|{j}" for i in range(5) for j in (0, 1)}
        table = {}
        for q in QUANTILES:
            e = art["bids"][str(HORIZON_S)][q]
            fb = _num(e.get("fallback"), -1, 1)
            buckets = {k: _num(v, -1, 1) for k, v in e["buckets"].items()}
            if e.get("kind") != "anchored_change" or fb is None or buckets.keys() - allowed or None in buckets.values():
                return None
            table[q] = (fb, buckets)
        if set(art["bids"][str(HORIZON_S)]) != set(QUANTILES):
            return None
        return table
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def predict(table, bid, ask):
    key = bid_bucket(bid, ask)
    return {q: min(1.0, max(0.0, bid + buckets.get(key, fb))) for q, (fb, buckets) in table.items()}


def _quote(row, side, entry):
    """(price) if the row carries a size-qualified, uncrossed executable price for this side, else None."""
    ak, asz, bk, bsz = SIDES[side]
    bid, ask = _num(row.get(bk), .0001, .9999), _num(row.get(ak), .0001, .9999)
    if bid is not None and ask is not None and bid > ask:
        return None
    if entry:
        return ask if _num(row.get(asz), 1) is not None else None
    return bid if _num(row.get(bsz), 1) is not None else None


class BidShadow:
    def __init__(self, artifact=ARTIFACT_PATH, out=OUT_PATH, sha=ARTIFACT_SHA):
        self.table, self.out, self.lock = load(artifact, sha), Path(out), threading.Lock()
        self.pending, self.last_slot = [], None
        self.counts = {"predictions": 0, "observed": 0, "missed_entry": 0, "unobserved": 0}

    def _write(self, rec):
        try:
            if self.out.exists() and self.out.stat().st_size > MAX_OUT_BYTES:
                return
            with self.lock, open(self.out, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
        except OSError:
            pass

    def step(self, ts, market, row, fresh):
        """Called once per quote-loop pass with the latest row; never raises into the service."""
        if self.table is None or market is None:
            return
        t = ts - market["opens"]
        qt = _num((row or {}).get("quote_t"), -1e9) if row is not None else None
        # 1) advance pending decisions with the newest RECEIVED quote
        for p in list(self.pending):
            if p["ticker"] != market["ticker"] or t > p["deadline"]:
                self._close(p, "missed_entry" if p["entry"] is None else "unobserved")
                continue
            if row is None or qt is None:
                continue
            if p["entry"] is None:
                if p["d"] + DELAY_S <= qt <= p["d"] + DELAY_S + FILL_WINDOW_S:
                    a = _quote(row, p["side"], True)
                    if a is not None and a <= p["ask"] + 1e-9:
                        p["entry"], p["entry_t"] = a, qt
                        p["deadline"] = qt + HORIZON_S + DELAY_S + FILL_WINDOW_S
                elif qt > p["d"] + DELAY_S + FILL_WINDOW_S:
                    self._close(p, "missed_entry")
            else:
                lo = p["entry_t"] + HORIZON_S + DELAY_S
                if lo <= qt <= lo + FILL_WINDOW_S:
                    b = _quote(row, p["side"], False)
                    if b is not None:
                        self._close(p, "observed", b)
                elif qt > lo + FILL_WINDOW_S:
                    self._close(p, "unobserved")
        # 2) new decisions on the 30 s market-time grid
        slot = (market["ticker"], int(t // STEP_S))
        if slot == self.last_slot or not fresh or row is None or qt is None:
            return
        self.last_slot = slot
        if t + DELAY_S + FILL_WINDOW_S + HORIZON_S + DELAY_S + FILL_WINDOW_S >= CLOSE_S:
            return
        for side in SIDES:
            bid, ask = _quote(row, side, False), _quote(row, side, True)
            if bid is None or ask is None:
                continue
            q = predict(self.table, bid, ask)
            p = {"kind": "prediction", "ts": round(ts, 3), "ticker": market["ticker"], "side": side, "d": round(qt, 3),
                 "bid": bid, "ask": ask, "q10": round(q["0.1"], 4), "q50": round(q["0.5"], 4), "q90": round(q["0.9"], 4),
                 "horizon_s": HORIZON_S, "delay_s": DELAY_S, "artifact_sha256": ARTIFACT_SHA}
            self._write(p)
            self.counts["predictions"] += 1
            self.pending.append(dict(p, entry=None, entry_t=None, deadline=qt + DELAY_S + FILL_WINDOW_S))

    def _close(self, p, status, bid=None):
        self.pending.remove(p)
        self.counts[status] += 1
        self._write({"kind": "outcome", "ticker": p["ticker"], "side": p["side"], "d": p["d"], "status": status,
                     "entry": p["entry"], "entry_t": p["entry_t"], "future_bid": bid})

    def summary(self):
        return {"status": "SHADOW INFERENCE" if self.table else "MODEL UNAVAILABLE", **self.counts,
                "pending": len(self.pending), "artifact_sha256": ARTIFACT_SHA if self.table else None,
                "label": "BIDSHADOW-1 · anchored 120 s executable-bid quantiles (Q10/Q50/Q90) · research price "
                         "forecast · not a BUY strategy · no alerts"}
