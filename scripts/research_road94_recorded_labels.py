"""Strict offline adapter for the 90287 recorder's fixed-horizon diagnostics."""
from __future__ import annotations

import math

# Names written by the pinned recorder revision. Positions, not these names,
# identify the features returned by PR #49 at that revision.
RECORDER_V2_NAMES = (
    "ask", "spread", "time_remaining", "own_bid_move_5s", "own_bid_move_since_open",
    "opp_bid_move_5s", "opp_bid_move_prev", "own_ask_move_5s", "opp_ask_move_5s",
    "opp_spread", "opp_ask", "opp_moved_own_static", "depth_imbalance",
    "bid_depth_add_minus_remove", "ask_depth_add_minus_remove",
)
FEATURE_NAMES = (
    "ask", "spread", "time_remaining", "target_minus_ask", "own_bid_move_5s",
    "own_bid_move_trailing", "opp_bid_move_5s", "own_ask_move_5s", "opp_ask_move_5s",
    "opp_spread", "opp_ask", "opp_priority_spike", "depth_imbalance",
    "net_bid_queue_change", "net_ask_queue_change", "bid_add_minus_ask_add",
)
HORIZONS = (5, 10, 15, 20, 30, 45, 60, 120)


def finite(n):
    return type(n) in (float, int) and math.isfinite(n)


def decode_feature(row):
    if (row.get("model_id") != "flip_specialist_features_v2"
            or tuple(row.get("feature_names", ())) != RECORDER_V2_NAMES):
        raise ValueError("unknown recorder feature schema")
    vector = row["features"]
    t, recorded, ask, bid = (row[k] for k in ("decision_t", "recorded_at", "ask", "bid"))
    if (len(vector) != 15 or not all(map(finite, (*vector, t, recorded, ask, bid)))
            or not 0 < bid <= ask < 1 or abs(vector[0]-ask) > 1e-8 or abs(vector[1]-(ask-bid)) > 1e-8
            or not 0 <= recorded-t <= 30 or row["side"] not in ("UP", "DOWN")
            or not isinstance(row["market"], str) or not row["market"]):
        raise ValueError("invalid recorder feature or receipt time")
    return f'{row["market"]}|{row["side"]}|{t:.6f}', dict(zip(FEATURE_NAMES[:3]+FEATURE_NAMES[4:], vector, strict=True))


def labelled_row(feature, outcome):
    """Join one recorder decision/outcome. This endpoint is diagnostic only."""
    key, values = decode_feature(feature)
    if outcome is None:
        return {"features": values, "status": "missing_outcome", "gross_move": None}
    h, status = outcome["horizon_s"], outcome["status"]
    if (outcome.get("model_id") != "flip_specialist_outcomes_v2" or h not in HORIZONS
            or outcome["feature_key"] != key or any(outcome[k] != feature[k] for k in ("side", "market", "decision_t", "ask"))
            or status not in ("scored", "late_gap", "beyond_expiry", "no_observation_before_close")):
        raise ValueError("invalid recorder outcome identity")
    gross = net_slippage = None
    if status == "scored":
        observed, bid = outcome["observed_t"], outcome["bid"]
        if (not all(map(finite, (observed, bid))) or not 0 < bid < 1
                or not 0 <= observed - feature["decision_t"] - h <= 5):
            raise ValueError("invalid fixed-horizon observation")
        gross = bid - feature["ask"]
        net_slippage = gross - .01
    return {"features": values, "status": status, "horizon_s": h, "gross_move": gross,
            "modeled_after_slippage": net_slippage, "after_fees": None}


def load_labelled_rows(db, features, outcomes, *, start, end, horizon):
    """Stream one authorized diagnostic window into a disposable SQLite join."""
    import json

    if not all(map(finite, (start, end))) or start >= end or horizon not in HORIZONS:
        raise ValueError("invalid diagnostic interval or horizon")

    def records(stream):
        while line := stream.readline(65537):
            if len(line) > 65536:
                raise ValueError("recorder row exceeded byte cap")
            row = json.loads(line)
            t = row["decision_t"]
            if not finite(t) or not start <= t < end:
                raise ValueError("recorder export crosses the authorized window")
            yield row

    # A unique identity rejects duplicates outright. The caller supplies a
    # fresh scratch database and independently verified development exports.
    with db:
        db.execute("CREATE TEMP TABLE recorder_features (id TEXT PRIMARY KEY, row TEXT)")
        db.execute("CREATE TEMP TABLE recorder_outcomes (id TEXT PRIMARY KEY, row TEXT)")
        for row in records(features):
            key, _ = decode_feature(row)
            db.execute("INSERT INTO recorder_features VALUES (?, ?)", (key, json.dumps(row)))
        for row in records(outcomes):
            if row["horizon_s"] == horizon:
                db.execute("INSERT INTO recorder_outcomes VALUES (?, ?)", (row["feature_key"], json.dumps(row)))
        if db.execute("""SELECT 1 FROM recorder_outcomes o LEFT JOIN recorder_features f USING (id)
                         WHERE f.id IS NULL LIMIT 1""").fetchone():
            raise ValueError("recorder outcome has no matching decision")
    for feature, outcome in db.execute("""SELECT f.row, o.row FROM recorder_features f
                                          LEFT JOIN recorder_outcomes o USING (id) ORDER BY f.id"""):
        row = json.loads(feature)
        yield {"market": row["market"], "side": row["side"], "decision_t": row["decision_t"],
               **labelled_row(row, json.loads(outcome) if outcome else None)}
