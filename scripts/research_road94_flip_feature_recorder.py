"""Continuous causal-feature recorder and live outcome scorer for the PR #49 FLIP specialists (90286). RESEARCH ONLY.

Never actionable. Runs beside the V0 monitor as a separate baseline (V0 is not modified by this file).

For each side (UP and DOWN) priced at or below LOW_PRICE_MAX it records one causal feature vector per second per market
side (causal_features() from PR #49). Every recorded decision is then scored incrementally as its horizons mature
(HORIZONS seconds after the decision, measured on the receipt clock): the first executable bid observed at or after
decision + horizon is compared with the executable ask at decision. Rebounds and non-rebounds are both written.

Outcome statuses, kept separate and never mixed into 'scored':
  scored                         bid observed within MAX_LAG_S of the horizon
  late_gap                       next valid quote arrived more than MAX_LAG_S after the horizon (data gap)
  beyond_expiry                  horizon falls after the market closed
  no_observation_before_close    market closed before any valid quote reached the horizon

Fees: the fee multiplier for KXBTC15M is not verified in this code, so no fee is subtracted. Outcome rows say so.
Slippage is the owner's modeled primary assumption (0.005 per fill, 90281), recorded separately from the gross move.

target column: causal_features() takes a target price. No forecast target is chosen here, so the target is set to the
current ask itself (target - ask = 0 for every row). Feature 4 is therefore constant and carries no information.

Outputs:
  ~/.kalshi-research/prospective/flip_specialist_features.jsonl   one row per recorded decision
  ~/.kalshi-research/prospective/flip_specialist_outcomes.jsonl   one row per (decision, horizon) outcome
  ~/.kalshi-research/flip_feature_recorder_heartbeat.jsonl
Pending decisions are held in memory only. Decisions still pending at a restart have no outcome row and are reported
as unscored, never guessed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter, deque
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__))))
_MAIN = os.environ.get("ROAD90_MAIN_SCRIPTS", "")          # main-branch scripts (monitor, book, shadow scorer)
if _MAIN:
    sys.path.append(_MAIN)                                   # appended: PR #49 modules take precedence on name clashes

import importlib.util as _ilu  # noqa: E402

# The main-branch V0 monitor is loaded by explicit path under its own name: this worktree has an unrelated module with
# the same file name, so a plain import would silently pick the wrong one (90286).
if not _MAIN:
    raise SystemExit("ROAD90_MAIN_SCRIPTS must point at the main-branch scripts folder")
_spec = _ilu.spec_from_file_location("v0_flip_monitor", Path(_MAIN) / "research_road90_flip_monitor.py")
FM = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(FM)
# The V0 monitor module puts the main-branch folder first on sys.path when it loads. Restore PR #49 precedence.
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:] = [_HERE] + [x for x in sys.path if x != _HERE]
import research_road94_flip_live_tape as LT  # noqa: E402
from research_road94_flip_intelligence import causal_features  # noqa: E402

LOW_PRICE_MAX = 0.20
MIN_GAP_S = 1.0                                             # at most one record per market, side and second
HORIZONS = (5, 10, 15, 20, 30, 45, 60, 120)                     # seconds after decision (owner 90286 Appendix C)
MAX_LAG_S = 5.0                                             # a bid later than horizon + this is a data gap, not a score
SLIPPAGE_MODELED = 0.005                                    # owner-authorized primary slippage per fill (90281)
ROUND_TRIP_SLIPPAGE = 2 * SLIPPAGE_MODELED                  # entry fill and exit fill each pay the slippage (90287)
FEE_STATUS = "unverified_official_schedule_not_retrieved"  # no fee value is invented; net-after-fee is left null
BAND_EDGES = (0.01, 0.02, 0.03, 0.05, 0.10, 0.15, 0.20, 1.0)  # ask bands for the observed-price histogram
MEMORY_BUDGET_MB = FM.MEMORY_BUDGET_MB
PROSPECTIVE = Path(os.path.expanduser("~/.kalshi-research/prospective"))
# v2 (90287): the constant target-minus-ask feature is removed, and outcomes carry round-trip slippage. v1 files are
# kept unchanged as evidence of the earlier definitions and are not mixed with v2 rows.
LEDGER = PROSPECTIVE / "flip_specialist_features_v2.jsonl"
OUTCOMES = PROSPECTIVE / "flip_specialist_outcomes_v2.jsonl"
# causal_features() returns 16 values in this order; index 3 was target - ask, which equals 0 for every row because the
# target was the current ask. It is not a feature, so it is dropped here (15 kept). The label lives in the outcome ledger.
TARGET_INDEX = 3
FEATURE_NAMES = ("ask", "spread", "time_remaining", "own_bid_move_5s", "own_bid_move_since_open", "opp_bid_move_5s",
                 "opp_bid_move_prev", "own_ask_move_5s", "opp_ask_move_5s", "opp_spread", "opp_ask",
                 "opp_moved_own_static", "depth_imbalance", "bid_depth_add_minus_remove",
                 "ask_depth_add_minus_remove")
LABEL_DEFINITION = "round_trip_appreciation: bid_h - ask - 2*slippage - fees (fees unverified; see outcome rows)"
HEARTBEAT = Path(os.path.expanduser("~/.kalshi-research/flip_feature_recorder_heartbeat.jsonl"))


def _beat(**fields):
    HEARTBEAT.parent.mkdir(parents=True, exist_ok=True)
    with open(HEARTBEAT, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **fields}) + "\n")


def _band(ask: float) -> str:
    lo = 0.0
    for edge in BAND_EDGES:
        if ask <= edge:
            return f"{lo * 100:g}-{edge * 100:g}c"
        lo = edge
    return "above"


class _Sample:
    __slots__ = ("t", "side", "ask", "bid")

    def __init__(self, t, side, ask, bid):
        self.t, self.side, self.ask, self.bid = t, side, ask, bid


class FeatureMonitor(FM.Monitor):
    """V0 monitor's ingestion, with the specialist tape, feature recording and incremental outcome scoring."""

    def __init__(self, record_dir, ledger, features=LEDGER, outcomes=OUTCOMES, **kw):
        super().__init__(record_dir=record_dir, ledger=ledger, **kw)
        # No startup discard: the newest file is read from its beginning so that live books are rebuilt from the earlier
        # snapshots at once. Catch-up states are history and are refused by the lag rule in _evaluate (90286).
        self.first = False
        self.tape = LT.RollingTape()
        self.last_rec: dict = {}
        self.features_path = Path(features)
        self.outcomes_path = Path(outcomes)
        # waiting[(market, side, horizon)] -> deque of (decision_t, ask, feature_key), oldest first (decisions arrive in time order)
        self.waiting: dict = {}
        self.feature_counts = {"rows": 0, "low_price_obs": 0, "recorded": 0, "none_features": 0,
                               "scored": 0, "late_gap": 0, "beyond_expiry": 0, "no_observation_before_close": 0}
        self.band_counts: Counter = Counter()
        self._closes: dict = {}

    # ---- ingestion -------------------------------------------------------------------------------------------------
    def _close(self, tk: str):
        """Market close epoch, cached per ticker (the parse is pure; the cache is pruned with the market)."""
        if tk not in self._closes:
            self._closes[tk] = FM.SS.market_close_epoch(tk)
        return self._closes[tk]

    def _evaluate(self, tk: str, t: float, now: float):
        book = self.books.get(tk)
        close = self._close(tk)
        if close is not None and t >= close:
            self._finalize_market(tk, close)
            self.counts["rejected_expired"] += 1
            self.tape.rows.pop(tk, None)
            return
        if book is None or not book.valid:
            self.tape.rows.pop(tk, None)                    # invalid book: drop its tape, never bridge a gap
            return
        if close is None:
            return
        opened = close - LT.MARKET_SECONDS
        row = LT.quote_row(book, opened, t)
        if row is None:
            return
        self.feature_counts["rows"] += 1
        self._advance_outcomes(tk, t, row)
        if now - t > FM.FR.MAX_RECORD_LAG_S:
            # Catch-up or a stalled reader: these states are history, not prospective decisions. Never recorded
            # (same rule as the V0 ledger). The tape is dropped so later rows never bridge the lagged gap.
            self.feature_counts["refused_catchup"] = self.feature_counts.get("refused_catchup", 0) + 1
            self.tape.rows.pop(tk, None)
            return
        for side, ask_key in (("UP", "ua"), ("DOWN", "da")):
            self.band_counts[(side, _band(row[ask_key]))] += 1          # observed price histogram (every valid state)
        self.tape.add(tk, row)
        low = [(side, ask_key, bid_key) for side, ask_key, bid_key in (("UP", "ua", "ub"), ("DOWN", "da", "db"))
               if row[ask_key] <= LOW_PRICE_MAX]
        if not low:
            return
        self.feature_counts["low_price_obs"] += len(low)
        due = [x for x in low if not ((tk, x[0]) in self.last_rec and t - self.last_rec[(tk, x[0])] < MIN_GAP_S)]
        if not due:
            return
        # The tape copy is built only for states that will be recorded. Building it on every event made ingestion
        # quadratic in the tape length and fell behind the live feed (90286).
        tape = self.tape.tape(tk)
        if len(tape) < 2:
            return
        times = [r["t"] for r in tape]
        for side, ask_key, bid_key in due:
            ask = row[ask_key]
            s = _Sample(t=row["t"], side=side, ask=ask, bid=row[bid_key])
            feats = causal_features(s, tape, times, ask)
            if feats is None:
                self.feature_counts["none_features"] += 1
                continue
            self.last_rec[(tk, side)] = t
            self._write(tk, side, t, ask, row[bid_key], feats, now)

    # ---- feature ledger --------------------------------------------------------------------------------------------
    def _write(self, tk, side, t, ask, bid, feats, now):
        self.features_path.parent.mkdir(parents=True, exist_ok=True)
        kept = [float(x) for i, x in enumerate(feats) if i != TARGET_INDEX]
        rec = {"market": tk, "side": side, "decision_t": t, "recorded_at": now, "ask": ask, "bid": bid,
               "features": kept, "feature_names": list(FEATURE_NAMES), "label_definition": LABEL_DEFINITION,
               "status_note": "feature_recording_unvalidated", "model_id": "flip_specialist_features_v2"}
        with open(self.features_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
        self.feature_counts["recorded"] += 1
        key = f"{tk}|{side}|{t:.6f}"
        for h in HORIZONS:
            self.waiting.setdefault((tk, side, h), deque()).append((t, ask, key))

    # ---- outcome scoring -------------------------------------------------------------------------------------------
    def _advance_outcomes(self, tk: str, t: float, row: dict):
        """Score every waiting decision whose horizon has been reached by this receipt. O(1) per horizon per event."""
        for side, bid_key in (("UP", "ub"), ("DOWN", "db")):
            bid = row[bid_key]
            for h in HORIZONS:
                q = self.waiting.get((tk, side, h))
                while q and t >= q[0][0] + h:
                    t0, ask, key = q.popleft()
                    lag = t - (t0 + h)
                    status = "scored" if lag <= MAX_LAG_S else "late_gap"
                    self._outcome(tk, side, h, t0, ask, key, status, bid=bid, observed_t=t, lag=lag)
                if q is not None and not q:
                    del self.waiting[(tk, side, h)]

    def _finalize_market(self, tk: str, close: float):
        """Market closed: settle what can no longer be scored, with the reason. Nothing is filled in from later data."""
        for side in ("UP", "DOWN"):
            for h in HORIZONS:
                q = self.waiting.pop((tk, side, h), None)
                while q:
                    t0, ask, key = q.popleft()
                    status = "beyond_expiry" if t0 + h > close else "no_observation_before_close"
                    self._outcome(tk, side, h, t0, ask, key, status, bid=None, observed_t=None, lag=None)

    def _outcome(self, tk, side, h, t0, ask, key, status, bid, observed_t, lag):
        scored = status == "scored"
        rec = {"market": tk, "side": side, "horizon_s": h, "decision_t": t0, "feature_key": key,
               "ask": ask, "status": status, "observed_t": observed_t,
               "lag_s": None if lag is None else round(lag, 3),
               "bid": bid if observed_t is not None else None,
               "appreciation_gross": round(bid - ask, 4) if scored else None,
               # entry fill at ask + slippage, exit fill at bid - slippage (both fills pay the slippage)
               "entry_fill_modeled": round(ask + SLIPPAGE_MODELED, 4) if scored else None,
               "exit_fill_modeled": round(bid - SLIPPAGE_MODELED, 4) if scored else None,
               "round_trip_slippage": ROUND_TRIP_SLIPPAGE,
               "appreciation_round_trip_after_slippage": round(bid - ask - ROUND_TRIP_SLIPPAGE, 4) if scored else None,
               "fee_status": FEE_STATUS, "fee_entry": None, "fee_exit": None,
               "appreciation_after_fees": None,
               "recorded_at": time.time(), "model_id": "flip_specialist_outcomes_v2",
               "status_note": "outcome_unvalidated"}
        self.outcomes_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.outcomes_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
        self.feature_counts[status] = self.feature_counts.get(status, 0) + 1

    def pending_outcomes(self) -> int:
        return sum(len(q) for q in self.waiting.values())

    # ---- bounded state ---------------------------------------------------------------------------------------------
    def prune(self, now: float):
        super().prune(now)
        for tk in {k[0] for k in self.waiting}:
            close = FM.SS.market_close_epoch(tk)
            if close is None or now > close + FM.PRUNE_AFTER_CLOSE_S:
                self._finalize_market(tk, close if close is not None else 0.0)
        for key in list(self.last_rec):
            close = FM.SS.market_close_epoch(key[0])
            if close is None or now > close + FM.PRUNE_AFTER_CLOSE_S:
                del self.last_rec[key]
        for tk in list(self.tape.rows):
            close = FM.SS.market_close_epoch(tk)
            if close is None or now > close + FM.PRUNE_AFTER_CLOSE_S:
                del self.tape.rows[tk]
        for tk in list(self._closes):
            close = self._closes[tk]
            if close is None or now > close + FM.PRUNE_AFTER_CLOSE_S:
                del self._closes[tk]


def run(poll_s: float, max_steps, record_dir: Path, ledger: Path, outcomes: Path):
    import gc
    mon = FeatureMonitor(record_dir=record_dir, ledger=ledger, outcomes=outcomes)
    _beat(event="start", pid=os.getpid())
    n, last = 0, 0.0
    while True:
        more = False
        try:
            more = bool(mon.step())
        except Exception as exc:
            _beat(event="error", pid=os.getpid(), reason=f"{type(exc).__name__}: {str(exc)[:160]}")
            time.sleep(max(poll_s, 5.0))
        n += 1
        rss = FM.rss_mb()
        if rss is not None and rss > MEMORY_BUDGET_MB:
            mon.prune(time.time())
            gc.collect()
            _beat(event="memory_over_budget", pid=os.getpid(), rss_mb=rss, rss_after_mb=FM.rss_mb(),
                  budget_mb=MEMORY_BUDGET_MB)
        if time.time() - last >= 60.0:
            last = time.time()
            try:                                  # a heartbeat failure must never stop the recorder (90286)
                _beat(event="heartbeat", pid=os.getpid(), rss_mb=rss, **mon.counts, **mon.feature_counts,
                      pending_outcomes=mon.pending_outcomes(), markets_with_pending=len({k[0] for k in mon.waiting}),
                      file=(mon.tail.path.name if mon.tail else None),
                      bands={f"{s}:{b}": c for (s, b), c in sorted(mon.band_counts.items())})
            except Exception as exc:
                _beat(event="heartbeat_error", pid=os.getpid(), reason=f"{type(exc).__name__}: {str(exc)[:160]}")
        if max_steps is not None and n >= max_steps:
            break
        if not more:
            time.sleep(poll_s)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--poll", type=float, default=5.0)
    ap.add_argument("--max-steps", type=int, default=None)
    ap.add_argument("--record-dir", default=str(FM.RECORD_DIR))
    ap.add_argument("--ledger", default=str(LEDGER))
    ap.add_argument("--outcomes", default=str(OUTCOMES))
    a = ap.parse_args(argv)
    run(a.poll, a.max_steps, Path(a.record_dir), Path(a.ledger), Path(a.outcomes))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
