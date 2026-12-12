"""Paper-trading engine: $2 cap incl. fees, single exposure, confirmed fills only, exits on executable bids, limits."""
import ast
import json
from pathlib import Path

import pytest

from src.paper_trading.engine import Config, Engine, Ledger, Quote, fee, summary

ROOT = Path(__file__).resolve().parents[1]
OPEN, CLOSE = 1_000_000.0, 1_000_900.0


def q(ts, yes_bid, no_bid, size=100.0, ticker="T", status="open"):
    return Quote(ticker, yes_bid, size, no_bid, size, ts, status)


def sig(ticker="T", side="UP"):
    return {"ticker": ticker, "side": side, "strategy": "TEST", "opens_ts": OPEN, "closes_ts": CLOSE}


def _sub(tmp_path, name):
    (tmp_path / name).mkdir()
    return tmp_path / name


def engine(tmp_path, **kw):
    return Engine(Config(**kw), Ledger(tmp_path / "l.db"))


def test_fee_matches_kalshi_quadratic_rounded_up():
    assert fee(0.50, 1) == 0.02 and fee(0.50, 3) == 0.06 and fee(0.10, 1) == 0.01 and fee(0.5, 0) == 0.0


def test_entry_never_exceeds_two_dollars_including_fee(tmp_path):
    e = engine(tmp_path)
    for ask in (0.15, 0.33, 0.5, 0.51, 0.66, 0.85):
        n = e.entry_size(ask, 1.0)
        assert n >= 1 and n * ask + fee(ask, n) <= 2.00 + 1e-9 and (n + 1) * ask + fee(ask, n + 1) > 2.00


def test_fill_only_on_a_later_quote_and_partial_fill_cancels_the_rest(tmp_path):
    e = engine(tmp_path)
    assert e.on_signal(OPEN + 5, q(OPEN + 5, 0.49, 0.50), sig())          # UP ask = 0.50
    order = next(iter(e.orders.values()))
    assert order.qty == 3 and not e.positions                              # 3*.50 + .06 = 1.56; 4 -> 2.08
    e.on_quote(OPEN + 5.2, q(OPEN + 5.2, 0.49, 0.50))                     # before latency: nothing assumed
    assert not e.positions and e.orders
    e.on_quote(OPEN + 6, Quote("T", 0.49, 100, 0.50, 2, OPEN + 6))        # only 2 displayed at the ask
    pos = e.positions["T"]
    assert pos.qty == 2 and not e.orders and pos.entry_cost == pytest.approx(2 * 0.5 + fee(0.5, 2))
    assert [x[1] for x in e.ledger.events()][-1] == "PARTIAL_FILL"


def test_price_moved_away_is_a_missed_order_and_no_reentry(tmp_path):
    e = engine(tmp_path)
    e.on_signal(OPEN + 5, q(OPEN + 5, 0.49, 0.50), sig())
    e.on_quote(OPEN + 6, q(OPEN + 6, 0.52, 0.45))                          # ask now 0.55 > limit 0.50
    assert not e.positions and not e.orders
    assert not e.on_signal(OPEN + 7, q(OPEN + 7, 0.49, 0.50), sig())      # one entry attempt per market
    kinds = [x[1] for x in e.ledger.events()]
    assert "MISSED" in kinds and kinds[-1] == "SKIP"


def test_stale_or_disconnected_quotes_never_fill_and_expire(tmp_path):
    e = engine(tmp_path)
    e.on_signal(OPEN + 5, q(OPEN + 5, 0.49, 0.50), sig())
    e.on_quote(OPEN + 12, q(OPEN + 5.6, 0.49, 0.50))                       # 6.4 s old > 5 s stale bound
    assert e.orders and not e.positions
    e.on_quote(OPEN + 16, None)                                            # feed down past the order timeout
    assert not e.orders and not e.positions and e.ledger.events()[-1][1] == "MISSED"
    assert not e.on_signal(OPEN + 20, q(OPEN + 10, 0.49, 0.50), sig("U"))  # stale quote blocks entries


def _open_position(e):
    e.on_signal(OPEN + 5, q(OPEN + 5, 0.49, 0.50), sig())
    e.on_quote(OPEN + 6, q(OPEN + 6, 0.49, 0.50))
    return e.positions["T"]


def test_profit_target_uses_executable_bid_net_of_both_fees(tmp_path):
    e = engine(tmp_path, profit_target_net=0.10)
    pos = _open_position(e)                                                # 3 @ .50, cost 1.56
    e.on_quote(OPEN + 30, q(OPEN + 30, 0.53, 0.46))                        # net 3*.53-.06-1.56 = -0.03: hold
    assert not e.orders
    e.on_quote(OPEN + 40, q(OPEN + 40, 0.58, 0.41))                        # net 1.74-.06-1.56 = 0.12: sell
    sell = next(iter(e.orders.values()))
    assert sell.action == "SELL" and sell.limit == 0.58 and sell.reason == "PROFIT_TARGET"
    assert "T" in e.positions                                              # not assumed filled
    e.on_quote(OPEN + 41, q(OPEN + 41, 0.58, 0.41))
    assert "T" not in e.positions
    closed = json.loads(e.ledger.events()[-1][8])
    assert closed["how"] == "SOLD" and closed["net"] == pytest.approx(3 * 0.58 - fee(0.58, 3) - pos.entry_cost)


def test_loss_limit_max_hold_and_settlement(tmp_path):
    e = engine(tmp_path, loss_limit_net=0.30)
    _open_position(e)
    e.on_quote(OPEN + 30, q(OPEN + 30, 0.40, 0.59))                        # net 1.20-.05-1.56 = -0.41
    assert next(iter(e.orders.values())).reason == "LOSS_LIMIT"
    e2 = engine(_sub(tmp_path, "b"), max_hold_s=60)
    _open_position(e2)
    e2.on_quote(OPEN + 70, q(OPEN + 70, 0.50, 0.49))
    assert next(iter(e2.orders.values())).reason == "MAX_HOLD"
    e3 = engine(_sub(tmp_path, "c"))
    _open_position(e3)
    e3.on_quote(CLOSE - 30, q(CLOSE - 30, 0.99, 0.005))                    # inside exit_before_close: hold
    assert not e3.orders
    e3.on_settlement(CLOSE + 5, "T", "UP")
    assert "T" not in e3.positions and json.loads(e3.ledger.events()[-1][8])["net"] == pytest.approx(3 - 1.56)


def test_daily_loss_cap_and_emergency_stop_halt_entries(tmp_path):
    e = engine(tmp_path, daily_loss_cap=1.0)
    _open_position(e)
    e.on_settlement(CLOSE + 5, "T", "DOWN")                                # -1.56 realised
    assert e.halted == "DAILY_LOSS_CAP"
    assert not e.on_signal(OPEN + 6, q(OPEN + 6, 0.49, 0.50, ticker="U"), sig("U"))
    e2 = engine(_sub(tmp_path, "e"))
    _open_position(e2)
    e2.on_quote(OPEN + 30, q(OPEN + 30, 0.50, 0.49), emergency=True)
    assert e2.halted == "EMERGENCY_STOP" and next(iter(e2.orders.values())).reason == "EMERGENCY_STOP"


def test_single_exposure_counts_pending_orders(tmp_path):
    e = engine(tmp_path)
    assert e.on_signal(OPEN + 5, q(OPEN + 5, 0.49, 0.50), sig("T"))
    assert not e.on_signal(OPEN + 5, q(OPEN + 5, 0.49, 0.50, ticker="U"), sig("U"))
    assert e.exposure() == 1


def test_ledger_is_append_only_and_summary_counts(tmp_path):
    import sqlite3
    e = engine(tmp_path)
    _open_position(e)
    e.on_settlement(CLOSE + 5, "T", "UP")
    with pytest.raises(sqlite3.DatabaseError):
        e.ledger.db.execute("UPDATE paper_events SET cash=999")
    with pytest.raises(sqlite3.DatabaseError):
        e.ledger.db.execute("DELETE FROM paper_events")
    s = summary(e.ledger.events(), 20.0)
    assert s["closed"] == 1 and s["wins"] == 1 and s["fills"] == 1 and s["fill_rate"] == 1.0 and s["mode"] == "PAPER"


def test_paper_ledger_waits_for_a_short_lock(tmp_path):
    import sqlite3
    import threading

    path = tmp_path / "locked.db"
    ledger = Ledger(path)
    blocker = sqlite3.connect(path, timeout=1, check_same_thread=False)
    blocker.execute("BEGIN EXCLUSIVE")

    def release():
        import time
        time.sleep(0.2)
        blocker.commit()
        blocker.close()

    thread = threading.Thread(target=release)
    thread.start()
    ledger.add(1.0, "LOCK_TEST", ticker="T", cash=20.0)
    thread.join()
    assert ledger.events()[-1][1] == "LOCK_TEST"


def test_no_order_code_or_live_imports_in_the_paper_package():
    for path in (ROOT / "src" / "paper_trading").glob("*.py"):
        text = path.read_text()
        tree = ast.parse(text)
        mods = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
               {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        assert not any(m.startswith(("src.clients", "src.orders", "src.jobs", "requests", "urllib", "http", "aiohttp"))
                       for m in mods), (path, mods)
        assert "portfolio/orders" not in text and "create_order" not in text
    from src.paper_trading.live_adapter import LiveAdapter, LiveTradingDisabled
    assert LiveAdapter.ENABLED is False
    with pytest.raises(LiveTradingDisabled):
        LiveAdapter()


def test_public_book_parser_matches_kalshi_format():
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    import paper_trader as pt
    live = {"orderbook_fp": {"no_dollars": [["0.4700", "5"], ["0.4800", "986.66"]], "yes_dollars": [["0.5100", "10921.16"]]}}
    qt = pt.parse_book("T", live, 1.0)
    assert qt.ask("UP") == (0.52, 986.66) and qt.bid("UP") == (0.51, 10921.16) and qt.ask("DOWN") == (0.49, 10921.16)
    legacy = pt.parse_book("T", {"orderbook": {"yes": [[51, 10]], "no": [[48, 7]]}}, 1.0)
    assert legacy.ask("UP") == (0.52, 7.0)
    empty = pt.parse_book("T", {"orderbook_fp": {"yes_dollars": [], "no_dollars": None}}, 1.0)
    assert empty.ask("UP") == (None, 0.0) and empty.bid("DOWN") == (None, 0.0)
    assert "portfolio" not in (ROOT / "scripts" / "paper_trader.py").read_text()
