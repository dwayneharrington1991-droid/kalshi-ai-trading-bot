"""Market metadata tests: network is faked; the evaluation path reads only the cache."""
import json
import research_road90_market_meta as M


def _fake(ticker):
    return {"open_t": 1.0, "close_t": 900.0, "status": "finalized", "fetched_at": 0.0}


def test_fetch_missing_writes_cache_and_skips_known_tickers(tmp_path):
    c = tmp_path / "m.json"
    out = M.fetch_missing(["KXBTC15M-A-1", "KXBTC15M-B-2"], cache_path=c, fetch=_fake)
    assert out["fetched"] == ["KXBTC15M-A-1", "KXBTC15M-B-2"] and out["failed"] == []
    again = M.fetch_missing(["KXBTC15M-A-1"], cache_path=c, fetch=lambda t: 1 / 0)
    assert again["fetched"] == [] and again["failed"] == []  # cached: no fetch attempted


def test_failures_are_reported_by_name_only_not_cached(tmp_path):
    c = tmp_path / "m.json"
    def boom(t):
        raise OSError("timeout")
    out = M.fetch_missing(["KXBTC15M-C-3"], cache_path=c, fetch=boom)
    assert out["failed"] == [{"ticker": "KXBTC15M-C-3", "error": "OSError"}]
    assert M.close_time_for("KXBTC15M-C-3", c) is None


def test_close_time_comes_from_cache_only(tmp_path):
    c = tmp_path / "m.json"
    M.fetch_missing(["KXBTC15M-D-4"], cache_path=c, fetch=_fake)
    assert M.close_time_for("KXBTC15M-D-4", c) == 900.0
    assert M.close_time_for("KXBTC15M-NOPE-5", c) is None


def test_malformed_ticker_is_refused_before_any_request(tmp_path):
    c = tmp_path / "m.json"
    out = M.fetch_missing(["../../etc"], cache_path=c, fetch=lambda t: M.fetch_one(t))
    assert out["failed"] and out["failed"][0]["error"] == "ValueError"
