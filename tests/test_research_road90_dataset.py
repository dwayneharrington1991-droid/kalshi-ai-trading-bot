"""Software-correctness tests for the causal decision converter. Fixtures are synthetic and are never
used as market predictions."""
import gzip
import json

import research_road90_dataset as ds


def dense(bid, ask, end=200.0, step=5.0):
    """Observations every `step` seconds, as a live feed provides (no unobserved gap)."""
    out = [(1.0, bid, ask)]
    t = step
    while t <= end:
        out.append((t, bid, ask))
        t += step
    return out


def _write(path, recs):
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        for r in recs:
            fh.write(json.dumps(r) + "\n")


def _market(tmp_path, ticker, open_iso, close_iso, quotes, extra_meta=True):
    """quotes: list of (received, yes_bid, yes_ask) with sizes 100. Builds snapshot + deltas that
    reproduce those top-of-book states."""
    recs = [{"received_at": 0.5, "type": "connected"}]
    if extra_meta:
        recs.append({"received_at": 0.6, "type": "market_metadata", "ticker": ticker,
                     "open_time": open_iso, "close_time": close_iso})
    first = quotes[0]
    recs.append({"received_at": first[0], "type": "orderbook_snapshot", "msg": {
        "market_ticker": ticker, "clock": 1,
        "yes_dollars_fp": [[f"{first[1]:.2f}", "100"]],
        "no_dollars_fp": [[f"{1 - first[2]:.2f}", "100"]]}})
    for k, (rec_t, bid, ask) in enumerate(quotes[1:], start=2):
        prev_bid, prev_ask = quotes[k - 2][1], quotes[k - 2][2]
        # Heartbeat: every observation is a message, as on a live feed, so age is measured from it.
        recs.append({"received_at": rec_t, "type": "orderbook_delta", "seq_status": "ok", "msg": {
            "market_ticker": ticker, "clock": k, "side": "yes", "price_dollars": f"{bid:.2f}",
            "delta_fp": "0"}})
        if bid != prev_bid:
            recs.append({"received_at": rec_t, "type": "orderbook_delta", "seq_status": "ok", "msg": {
                "market_ticker": ticker, "clock": k, "side": "yes", "price_dollars": f"{prev_bid:.2f}",
                "delta_fp": "-100"}})
            recs.append({"received_at": rec_t, "type": "orderbook_delta", "seq_status": "ok", "msg": {
                "market_ticker": ticker, "clock": k, "side": "yes", "price_dollars": f"{bid:.2f}",
                "delta_fp": "100"}})
        if ask != prev_ask:
            recs.append({"received_at": rec_t, "type": "orderbook_delta", "seq_status": "ok", "msg": {
                "market_ticker": ticker, "clock": k, "side": "no", "price_dollars": f"{1 - prev_ask:.2f}",
                "delta_fp": "-100"}})
            recs.append({"received_at": rec_t, "type": "orderbook_delta", "seq_status": "ok", "msg": {
                "market_ticker": ticker, "clock": k, "side": "no", "price_dollars": f"{1 - ask:.2f}",
                "delta_fp": "100"}})
    p = tmp_path / "ws_fixture.jsonl.gz"
    _write(p, recs)
    return p


def test_no_side_entry_and_exit_mirror_yes_book(tmp_path):
    # YES bid 0.40 / ask 0.42 -> NO ask 0.60, NO bid 0.58
    quotes = dense(0.40, 0.42, 200.0)
    p = _market(tmp_path, "T1", "2026-12-12T03:00:00Z", "2026-12-12T03:15:00Z", quotes)
    rows = ds.build([p])
    no = [r for r in rows if r["side"] == "no"]
    yes = [r for r in rows if r["side"] == "yes"]
    assert no and yes
    assert all(abs(r["entry_ask"] - 0.60) < 1e-9 for r in no)          # NO ask = 1 - YES bid
    assert all(abs(r["exit_bid_now"] - 0.58) < 1e-9 for r in no)       # NO bid = 1 - YES ask
    assert all(abs(r["entry_ask"] - 0.42) < 1e-9 for r in yes)


def test_entry_cap_and_bands_are_enforced(tmp_path):
    # NO ask 0.75 (YES bid 0.25) exceeds the 70-cent cap and must not appear on the NO side.
    quotes = dense(0.25, 0.27, 200.0)
    p = _market(tmp_path, "T2", "2026-12-12T03:00:00Z", "2026-12-12T03:15:00Z", quotes)
    rows = ds.build([p])
    assert not [r for r in rows if r["side"] == "no" and r["entry_ask"] > ds.ENTRY_CAP]
    yes = [r for r in rows if r["side"] == "yes"]
    assert yes and all("20-29" in r["bands"] for r in yes)


def test_no_prediction_beyond_market_close(tmp_path):
    quotes = dense(0.40, 0.42, 400.0)
    # close 300 s after the first quote: horizons longer than the remaining time must be absent
    p = _market(tmp_path, "T3", "2026-12-12T03:00:00Z", "2026-12-12T03:05:00Z", quotes)
    rows = ds.build([p])
    for r in rows:
        assert r["remaining_to_close_s"] is not None
        for key in r:
            if key.startswith("hit_"):
                H = int(key.split("_")[1].rstrip("s"))
                assert H <= r["remaining_to_close_s"] + 1e-6


def test_open_time_comes_from_metadata_not_first_observation(tmp_path):
    quotes = dense(0.40, 0.42, 200.0)
    p = _market(tmp_path, "T4", "2026-12-12T03:00:00Z", "2026-12-12T03:15:00Z", quotes)
    rows = ds.build([p])
    r = rows[0]
    assert r["first_observed_at"] == 1.0
    assert r["open_time"] != r["first_observed_at"]
    assert abs(r["elapsed_from_open_s"] - (r["t"] - r["open_time"])) < 1e-6


def test_missing_metadata_is_flagged_not_inferred(tmp_path):
    quotes = dense(0.40, 0.42, 200.0)
    p = _market(tmp_path, "T5", None, None, quotes, extra_meta=False)
    rows = ds.build([p])
    # Without venue close time no horizon can be checked against closure, so no labeled row is
    # produced for this market: nothing is inferred and nothing is counted as a miss.
    assert rows == []


def test_stale_quote_at_decision_time_is_excluded(tmp_path):
    # Only one quote at t=1; decisions at t>=16 see it as 15+ seconds old (> 10 s) and must be skipped.
    quotes = [(1.0, 0.40, 0.42), (400.0, 0.40, 0.42)]
    p = _market(tmp_path, "T6", "2026-12-12T03:00:00Z", "2026-12-12T03:30:00Z", quotes)
    rows = ds.build([p])
    assert all(r["quote_age_s"] <= ds.MAX_QUOTE_AGE_S for r in rows)


def test_audit_counts_every_excluded_candidate_with_reason(tmp_path):
    from collections import Counter
    quotes = [(1.0, 0.40, 0.42), (400.0, 0.40, 0.42)]   # sparse: stale at most decision times
    p = _market(tmp_path, "T7", "2026-12-12T03:00:00Z", "2026-12-12T03:30:00Z", quotes)
    audit = Counter()
    ds.build([p], audit=audit)
    assert audit["yes:stale_quote"] > 0
    assert audit["no:stale_quote"] > 0
    assert sum(v for k, v in audit.items() if k.startswith("yes:")) > 0
