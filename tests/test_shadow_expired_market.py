"""Prospective shadow predictions never use a market whose close has passed (90276)."""
from pathlib import Path

import research_road90_shadow_pass as SP

EXPIRED = "KXBTC15M-26DEC121500-00"      # closes 15:00 ET = 20:00 UTC = 1797105600
OPEN = "KXBTC15M-26DEC121515-15"         # closes 15:15 ET = 20:15 UTC = 1797106500


def test_ticker_close_epoch_matches_eastern_close():
    assert SP.market_close_epoch(EXPIRED) == 1797105600
    assert SP.market_close_epoch(OPEN) == 1797106500


def test_unreadable_ticker_fails_closed():
    assert SP.market_close_epoch("not-a-ticker") is None
    assert SP.market_close_epoch(None) is None
    assert SP.market_close_epoch("KXBTC15M-26FEB301500-00") is None   # impossible date


def test_selector_skips_newest_market_after_its_close(monkeypatch):
    last_t = 1797105660.0                 # 60 s after EXPIRED closed (all its decision times are later); OPEN still runs
    records = [
        {"type": "orderbook_snapshot", "received_at": last_t - 1000, "msg": {"market_ticker": OPEN}},
        {"type": "orderbook_snapshot", "received_at": last_t - 500, "msg": {"market_ticker": EXPIRED}},
        {"type": "ticker", "received_at": last_t, "msg": {}},
    ]
    monkeypatch.setattr(SP.BK, "iter_records", lambda rec: iter(records))
    ticker, ticks = SP._select_ticks(Path("x.jsonl.gz"))
    assert ticker == OPEN
    assert ticks and all(t < SP.market_close_epoch(OPEN) for t in ticks)


def test_no_open_market_yields_no_decisions(monkeypatch):
    last_t = 1797105660.0   # 60 s after EXPIRED closed
    records = [
        {"type": "orderbook_snapshot", "received_at": last_t - 500, "msg": {"market_ticker": EXPIRED}},
        {"type": "ticker", "received_at": last_t, "msg": {}},
    ]
    monkeypatch.setattr(SP.BK, "iter_records", lambda rec: iter(records))
    ticker, ticks = SP._select_ticks(Path("x.jsonl.gz"))
    assert ticks == []
