"""Read-only inference runner: decision-time snapshot -> research prediction record. NO alert, NO order, NO network.

Input: one or more recorded message files and a decision time T (epoch) and a market ticker.
Causality: only messages with received_at <= T are applied. Later messages are skipped, never read into the state.
Book: the same validity rules as research_road90_book.Book; a ticker's state history is CLEARED whenever its book is
invalidated (gap, reconnect), so no window ever spans a gap.
Model: each top-of-book checkpoint architecture (engine C, YES side) scores the snapshot via engine_c_adapter.emit.
Output: a JSON research record with research_only=true, alert=false, order=false, and one EngineOutput per architecture.
The emitted_at field equals decision_t: this is a replay, and no wall clock is read.
"""
from __future__ import annotations

import json
from math import ceil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import research_road90_book as BK  # noqa: E402
import research_road90_tensor as TN  # noqa: E402
import research_road90_engine_c_adapter as EC  # noqa: E402

SCHEMA = "road90-inference-record/1"


def snapshot(paths, ticker: str, decision_t: float, *, grid_length=None):
    """Return (states, skipped_after_T) for one ticker using only messages received at or before decision_t."""
    book = None
    states = []
    skipped = 0
    bucket = None
    if grid_length is not None and not 1 <= grid_length <= 512:
        raise ValueError("unsupported snapshot grid length")
    for path in sorted(paths):
        for rec in BK.iter_records(Path(path)):
            rtype = rec.get("type")
            received = float(rec.get("received_at", 0.0))
            if received > decision_t:
                skipped += 1
                continue
            if rtype == "orderbook_snapshot" and rec["msg"].get("market_ticker") == ticker:
                if book is None:
                    book = BK.Book(ticker)
                book.apply_snapshot(rec["msg"], received)
            elif rtype == "orderbook_delta" and rec["msg"].get("market_ticker") == ticker:
                if book is None:
                    book = BK.Book(ticker)
                if rec.get("seq_status", "").startswith("gap") or rec.get("seq_status") == "reset-or-duplicate":
                    book.invalidate()
                book.apply_delta(rec["msg"], received)
            elif rtype in ("gap_invalidated", "connected"):
                if book is not None:
                    book.invalidate()
            else:
                continue
            if book is None:
                continue
            if not book.valid:
                states.clear()          # no window may span an invalid period
                bucket = None
                continue
            lv = TN.levels_if_valid(book)
            if lv is not None:
                if grid_length is None:
                    states.append((received, lv))
                else:
                    # Preserve the last actual receipt at every integer grid
                    # point, including the state preceding the first point.
                    next_bucket = max(1 - grid_length, ceil(received - decision_t))
                    if states and received < states[-1][0]:
                        raise ValueError("out-of-order receipt in shadow snapshot")
                    if next_bucket == bucket:
                        states[-1] = received, lv
                    else:
                        states.append((received, lv))
                        bucket = next_bucket
    return states, skipped


def load_predictors() -> tuple:
    """Load every checkpoint ONCE (90186). Returns (manifest, {name: (pred, meta, fp)}). Reuse across decision times."""
    manifest = EC.load_manifest()
    loaded = {name: EC.load_predictor(name, manifest) for name in manifest["architectures"]}
    return manifest, loaded


def run(paths, ticker: str, decision_t: float, out: Path | None = None, preloaded: tuple | None = None,
        snapshot_fn=None) -> dict:
    states, skipped = (snapshot_fn or snapshot)(paths, ticker, decision_t)
    manifest, loaded = preloaded if preloaded is not None else load_predictors()
    outputs = []
    for name in manifest["architectures"]:
        pred, meta, fp = loaded[name]
        rec = EC.emit(pred, meta, fp, states, ticker, "yes", decision_t, decision_t)
        outputs.append(json.loads(rec.canonical_json()))
    record = {"schema": SCHEMA, "research_only": True, "alert": False, "order": False,
              "market_ticker": ticker, "decision_t": decision_t, "emitted_at": decision_t,
              "snapshot": {"states_in_window_source": len(states),
                           "newest_state_t": states[-1][0] if states else None,
                           "messages_after_decision_skipped": skipped},
              "outputs": outputs}
    if out is not None:
        out.write_text(json.dumps(record, indent=1, sort_keys=True), encoding="utf-8")
    return record
