"""Read-only Kalshi account sync for Smart Scalp (scripts/scalp_account.py) + real-position monitoring in the engine.

All fixtures are SYNTHETIC (generated keys / mocked transport). Covers: the no-write policy (no order, cancel,
amend or transfer is possible; a trading-capable key is refused before any portfolio read), BUY UP/DOWN, partial
and multiple fills, weighted-average entry, partial sales, exact fees/realized P&L, duplicates, contradictory
duplicates, out-of-order delivery, restart rebuild, settlement, old fills, permission denial, 429 backoff,
reconciliation against position_fp, and the engine's HOLD / EXIT WATCH / RISK / STALE states and alert dedup.
"""
import json
import re
import sys
from decimal import Decimal
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import scalp_account as sa  # noqa: E402
import scalp_notify as sn  # noqa: E402
import smart_scalp_service as ss  # noqa: E402

TK = "KXBTC15M-26NOV301530-30"
TK2 = "KXBTC15M-26NOV301545-45"
T0 = 1_796_070_000.0
KEY = "test-key-id-0000"


def fill(fid, outcome, count, yes_price, fee, ts, ticker=TK, **extra):
    yes = Decimal(str(yes_price))
    return {"fill_id": fid, "trade_id": fid, "order_id": "o-" + fid, "ticker": ticker, "market_ticker": ticker,
            "outcome_side": outcome, "book_side": "bid" if outcome == "yes" else "ask",
            "side": outcome, "action": "buy",          # a buy of `outcome` (live schema: action names buy/sell)
            "count_fp": f"{count:.2f}", "yes_price_dollars": f"{yes:.4f}", "no_price_dollars": f"{1 - yes:.4f}",
            "fee_cost": f"{fee:.4f}", "is_taker": True, "ts": int(ts), "exchange_index": 0, **extra}


def norm(raws):
    return [dict(sa.normalize_fill(r), received_at=r["ts"] + 1) for r in raws]


# ------------------------------------------------------------------------------------------- no-write policy
class Recorder:
    def __init__(self, routes=None):
        self.calls, self.routes = [], routes or {}

    def __call__(self, host, url, headers):
        self.calls.append((host, url, headers))
        path = url.split("?")[0]
        status, body = self.routes.get(path, (200, {}))
        return status, json.dumps(body(url) if callable(body) else body).encode()


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "get", "HEAD", "OPTIONS"])
@pytest.mark.parametrize("path", ["/trade-api/v2/portfolio/orders", "/trade-api/v2/portfolio/orders/abc",
                                  "/trade-api/v2/portfolio/orders/abc/amend", "/trade-api/v2/portfolio/orders/batched",
                                  "/trade-api/v2/portfolio/orders/abc/decrease", "/trade-api/v2/portfolio/transfer",
                                  "/trade-api/v2/portfolio/fills"])
def test_every_write_method_and_order_or_transfer_path_is_blocked_before_any_connection(method, path):
    rec = Recorder()
    t = sa.ReadOnlyTransport(KEY, lambda m: "sig", opener=rec)
    with pytest.raises(sa.WriteBlocked):
        t.request(method, path, {"ticker": TK})
    assert rec.calls == []


@pytest.mark.parametrize("path", ["/trade-api/v2/portfolio/orders", "/trade-api/v2/portfolio/transfer",
                                  "/trade-api/v2/portfolio/balance", "/trade-api/v2/api_keys/x", "/trade-api/v2/../x"])
def test_even_get_is_refused_outside_the_four_endpoint_allowlist(path):
    rec = Recorder()
    with pytest.raises(sa.WriteBlocked):
        sa.ReadOnlyTransport(KEY, lambda m: "sig", opener=rec).get(path)
    assert rec.calls == []


def test_source_has_no_write_capability():
    src = (Path(sa.__file__)).read_text(encoding="utf-8")
    assert not re.search(r"\b(POST|PUT|PATCH|DELETE)\b", src)
    assert "portfolio/orders" not in src and "/transfer" not in src and "amend" not in src.replace("amend or", "")
    assert not re.search(r"^\s*(import|from)\s+(httpx|requests|aiohttp)", src, re.M)
    assert "kalshi_client" not in src and "body=" not in src and "data=" not in src
    assert src.count("conn.request(") == 1 and "conn.request(READ_METHOD" in src and 'READ_METHOD = "GET"' in src
    assert set(sa.ALLOWED_GET) == {"/trade-api/v2/portfolio/fills", "/trade-api/v2/portfolio/positions",
                                   "/trade-api/v2/portfolio/settlements", "/trade-api/v2/api_keys"}


def test_unknown_query_parameters_and_values_are_refused():
    t = sa.ReadOnlyTransport(KEY, lambda m: "sig", opener=Recorder())
    for bad in ({"action": "buy"}, {"order_id": "x"}, {"min_ts": 1.5}, {"min_ts": True}, {"limit": [1]}):
        with pytest.raises(sa.WriteBlocked):
            t.get("/trade-api/v2/portfolio/fills", bad)


def test_signature_covers_timestamp_get_and_path_without_query():
    seen = []
    rec = Recorder({"/trade-api/v2/portfolio/fills": (200, {"fills": [], "cursor": ""})})
    t = sa.ReadOnlyTransport(KEY, lambda m: seen.append(m) or "sig", opener=rec)
    t.get("/trade-api/v2/portfolio/fills", {"min_ts": 5, "limit": 200})
    host, url, headers = rec.calls[0]
    assert host == "api.elections.kalshi.com" and url.startswith("/trade-api/v2/portfolio/fills?")
    assert seen[0] == headers["KALSHI-ACCESS-TIMESTAMP"] + "GET/trade-api/v2/portfolio/fills"


def keys_route(scopes, key=KEY, **extra):
    return (200, {"api_keys": [{"api_key_id": "other", "name": "x", "scopes": ["read", "write"]},
                               {"api_key_id": key, "name": "monitor", "scopes": scopes, **extra}]})


@pytest.mark.parametrize("scopes,status", [
    (["read"], "READ_ONLY_VERIFIED"), (["read", "read::portfolio_balance"], "READ_ONLY_VERIFIED"),
    (["read", "write"], "TRADING_CAPABLE_KEY_REFUSED"), (["read", "write::trade"], "TRADING_CAPABLE_KEY_REFUSED"),
    (["read", "write::transfer"], "TRADING_CAPABLE_KEY_REFUSED"), ([], "SCOPE_UNVERIFIED"),
    (["read::portfolio_balance"], "SCOPE_UNVERIFIED"), (["read", "admin"], "SCOPE_UNVERIFIED")])
def test_scope_verification(scopes, status):
    t = sa.ReadOnlyTransport(KEY, lambda m: "s", opener=Recorder({"/trade-api/v2/api_keys": keys_route(scopes)}))
    assert sa.verify_read_only(t, KEY)[0] == status


def test_trading_capable_key_never_reads_the_portfolio(tmp_path):
    rec = Recorder({"/trade-api/v2/api_keys": keys_route(["read", "write"])})
    sy = sa.Syncer(sa.Store(tmp_path / "a.sqlite3"), None, sa.ReadOnlyTransport(KEY, lambda m: "s", opener=rec), KEY,
                   clock=lambda: T0)
    sy.tick()
    assert sy.status == "TRADING_CAPABLE_KEY_REFUSED"
    assert [u.split("?")[0] for _, u, _ in rec.calls] == ["/trade-api/v2/api_keys"]
    assert sy.state(T0)["health"] == "TRADING_CAPABLE_KEY_REFUSED"


def test_key_missing_from_its_own_metadata_is_unverified():
    t = sa.ReadOnlyTransport(KEY, lambda m: "s", opener=Recorder({"/trade-api/v2/api_keys": keys_route(["read"], key="zz")}))
    assert sa.verify_read_only(t, KEY)[0] == "SCOPE_UNVERIFIED"


# ------------------------------------------------------------------------------------------- position maths
def test_buy_up_and_buy_down_sides_prices_fees():
    up = sa.build_positions(norm([fill("a", "yes", 5, 0.43, 0.09, T0)]))[0]
    assert (up["side"], up["qty"], up["avg_entry"], up["open_entry_fees"]) == ("UP", 5, Decimal("0.43"), Decimal("0.09"))
    down = sa.build_positions(norm([fill("b", "no", 3, 0.78, 0.05, T0)]))[0]
    assert (down["side"], down["qty"], down["avg_entry"]) == ("DOWN", 3, Decimal("0.22"))   # NO price = 1 - YES


def test_partial_fills_weighted_average_partial_sale_and_close_exact():
    raws = [fill("b1", "no", 2, 0.78, 0.03, T0), fill("b2", "no", 3, 0.76, 0.04, T0 + 1),   # DOWN 2@22 + 3@24
            fill("s1", "yes", 2, 0.64, 0.02, T0 + 60),                                     # sell DOWN 2 @ 36
            fill("s2", "yes", 3, 0.60, 0.03, T0 + 90)]                                     # sell DOWN 3 @ 40
    c = sa.build_positions(norm(raws))[0]
    avg = (Decimal("0.22") * 2 + Decimal("0.24") * 3) / 5
    r1 = 2 * (Decimal("0.36") - avg) - Decimal("0.02") - Decimal("0.07") * 2 / 5
    r2 = 3 * (Decimal("0.40") - avg) - Decimal("0.03") - (Decimal("0.07") - Decimal("0.07") * 2 / 5)
    kinds = [e["kind"] for e in c["events"]]
    assert kinds == ["BUY", "BUY_ADD", "SELL", "SELL_CLOSE"]
    assert c["events"][2]["realized"] == r1 and c["events"][2]["qty_after"] == 3
    assert c["status"] == "CLOSED" and c["close_reason"] == "SOLD" and c["realized"] == r1 + r2
    assert c["realized"] == 5 * Decimal("0.384") - 5 * avg - Decimal("0.12")    # proceeds - cost - all fees


def test_fractional_counts_and_fee_precision():
    c = sa.build_positions(norm([fill("f1", "yes", 1.25, 0.4123, 0.0123, T0), fill("f2", "yes", 0.75, 0.43, 0.0071, T0 + 1),
                                 fill("f3", "no", 0.50, 0.55, 0.0049, T0 + 5)]))[0]
    avg = (Decimal("1.25") * Decimal("0.4123") + Decimal("0.75") * Decimal("0.43")) / 2
    assert c["avg_entry"] == avg and c["qty"] == Decimal("1.5")
    assert c["events"][-1]["realized"] == Decimal("0.5") * (Decimal("0.55") - avg) - Decimal("0.0049") - Decimal("0.0194") / 4


def test_out_of_order_and_duplicate_delivery_give_the_same_position(tmp_path):
    raws = [fill("x1", "yes", 2, 0.40, 0.02, T0), fill("x2", "yes", 1, 0.46, 0.01, T0 + 3), fill("x3", "no", 1, 0.48, 0.01, T0 + 9)]
    st = sa.Store(tmp_path / "a.sqlite3")
    for r in [raws[2], raws[0], raws[2], raws[1], raws[0]]:
        st.add_fill(r, T0 + 20)
    assert st.db.execute("SELECT COUNT(*) FROM fills").fetchone()[0] == 3
    got = sa.build_positions(st.fills())
    want = sa.build_positions(norm(raws))
    assert [(c["qty"], c["avg_entry"], c["realized"]) for c in got] == [(c["qty"], c["avg_entry"], c["realized"]) for c in want]


def test_contradictory_duplicate_is_quarantined_and_flags_mismatch(tmp_path):
    st = sa.Store(tmp_path / "a.sqlite3")
    assert st.add_fill(fill("d1", "yes", 2, 0.40, 0.02, T0), T0 + 1)
    assert not st.add_fill(fill("d1", "yes", 5, 0.40, 0.02, T0), T0 + 2)        # same id, different count
    assert st.fills()[0]["count"] == 2
    assert "CONTRADICTORY" in st.db.execute("SELECT reason FROM quarantine").fetchone()[0]
    sy = sa.Syncer(st, clock=lambda: T0 + 3)
    sy.rebuild(T0 + 3)
    sy.position_snapshot_at = T0 + 10
    assert sy.state(T0 + 3)["open"][0]["reconciliation"].startswith("MISMATCH")


def test_ambiguous_records_are_quarantined_not_guessed(tmp_path):
    st = sa.Store(tmp_path / "a.sqlite3")
    bad = [dict(fill("q1", "yes", 1, 0.4, 0.01, T0), fee_cost=1),                     # integer fee: units unverified
           dict(fill("q2", "yes", 1, 0.4, 0.01, T0), book_side="ask"),               # conflicting direction
           dict(fill("q3", "yes", 1, 0.4, 0.01, T0), side="no"),                     # legacy contract disagrees
           dict(fill("q4", "yes", 1, 0.4, 0.01, T0), no_price_dollars="0.7000")]     # prices do not sum to $1
    assert not any(st.add_fill(r, T0) for r in bad)
    assert st.db.execute("SELECT COUNT(*) FROM quarantine").fetchone()[0] == 4
    assert st.db.execute("SELECT COUNT(*) FROM fills").fetchone()[0] == 0


def test_legacy_consistent_fields_and_non_btc_markets():
    legacy_only = {k: v for k, v in fill("l1", "no", 1, 0.3, 0.01, T0).items() if k not in ("outcome_side", "book_side")}
    f = sa.normalize_fill(dict(legacy_only, side="no", action="sell"))       # side = contract the fill added
    assert f["outcome"] == "no"
    assert not sa.Store.__new__(sa.Store) is None
    st = sa.Store(Path(__import__("tempfile").mkdtemp()) / "a.sqlite3")
    assert not st.add_fill(fill("e1", "yes", 1, 0.3, 0.01, T0, ticker="KXETH15M-26NOV301530-30"), T0)


def test_multiple_independent_positions_and_flip():
    raws = [fill("m1", "yes", 2, 0.40, 0.02, T0), fill("m2", "no", 4, 0.70, 0.03, T0 + 1, ticker=TK2),
            fill("m3", "no", 3, 0.45, 0.03, T0 + 5)]   # sells UP 2 @ 45 (YES price) and opens DOWN 1 @ 55
    cs = sa.build_positions(norm(raws))
    by = {(c["ticker"], c["side"]): c for c in cs}
    assert by[(TK2, "DOWN")]["qty"] == 4 and by[(TK2, "DOWN")]["avg_entry"] == Decimal("0.30")
    assert by[(TK, "UP")]["status"] == "CLOSED" and by[(TK, "UP")]["realized"] == 2 * Decimal("0.05") - Decimal("0.02") - Decimal("0.02")
    assert by[(TK, "DOWN")]["qty"] == 1 and by[(TK, "DOWN")]["avg_entry"] == Decimal("0.55")
    assert by[(TK, "DOWN")]["open_entry_fees"] == Decimal("0.01")


@pytest.mark.parametrize("result,payout", [("no", Decimal(1)), ("yes", Decimal(0))])
def test_settlement_closes_the_remainder(result, payout):
    fs = norm([fill("s1", "no", 5, 0.78, 0.09, T0), fill("s2", "yes", 2, 0.70, 0.02, T0 + 30)])
    c = sa.build_positions(fs, {TK: {"market_result": result, "settled_ts": T0 + 1000}})[0]
    assert c["status"] == "CLOSED" and c["close_reason"] == "SETTLED" and c["qty"] == 0
    assert c["events"][-1]["realized"] == 3 * (payout - Decimal("0.22")) - Decimal("0.09") * 3 / 5


def test_market_close_from_ticker():
    assert sa.market_close_ts(TK) == 1796070600.0   # 2026-11-30 15:30 ET == 20:30 UTC


# ------------------------------------------------------------------------------------------- syncer
def account_routes(fills_list, positions=None, scopes=("read",), settlements=()):
    return {"/trade-api/v2/api_keys": keys_route(list(scopes)),
            "/trade-api/v2/portfolio/fills": (200, lambda u: {"fills": list(fills_list), "cursor": ""}),
            "/trade-api/v2/portfolio/positions": (200, lambda u: {"market_positions": positions(), "cursor": ""}
                                                  if callable(positions) else {"market_positions": positions or [], "cursor": ""}),
            "/trade-api/v2/portfolio/settlements": (200, lambda u: {"settlements": list(settlements), "cursor": ""})}


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def syncer(tmp_path, routes, clock, outbox=True):
    ob = sn.Outbox(tmp_path / "n.sqlite3") if outbox else None
    rec = Recorder(routes)
    return sa.Syncer(sa.Store(tmp_path / "a.sqlite3"), ob, sa.ReadOnlyTransport(KEY, lambda m: "s", opener=rec), KEY,
                     clock=clock), rec, ob


def notices(ob):
    return ob.db.execute("SELECT kind, dedup_key, text FROM notices ORDER BY id").fetchall()


def test_buy_is_detected_alerted_once_and_survives_restart(tmp_path):
    clock = Clock(T0 + 2)
    fl = [fill("b1", "no", 5, 0.78, 0.09, T0)]
    pos = [{"ticker": TK, "position_fp": "-5.00"}]
    sy, rec, ob = syncer(tmp_path, account_routes(fl, pos), clock)
    sy.tick()
    clock.t += 6
    sy.tick()
    st = sy.state(clock.t)
    assert st["health"] == "CONNECTED" and st["open"][0]["side"] == "DOWN" and st["open"][0]["qty"] == 5
    assert st["open"][0]["reconciliation"] == "RECONCILED"
    assert KEY not in json.dumps(st)
    n = notices(ob)
    assert [k for k, _, _ in n] == ["REAL_FILL"]
    assert n[0][2].splitlines() == ["📍 POSITION CONFIRMED", f"BOUGHT: DOWN · TIME: {sa.local_time(T0)}",
                                    "ENTRY: 22¢ · CONTRACTS: 5 · INVESTED: $1.19",   # 5 x .22 + .09 fee
                                    "BTC 15M closes 1:30:00 PM MST · MONITORING FOR EXIT"]
    assert all(u.split("?")[0] in sa.ALLOWED_GET for _, u, _ in rec.calls)
    # restart: a new process on the same files rebuilds the same position and queues nothing new
    sy2, _, ob2 = syncer(tmp_path, account_routes(fl, pos), clock)
    sy2.tick()
    assert sy2.state(clock.t)["open"][0]["avg_entry"] == 0.22 and len(notices(ob2)) == 1


def test_partial_sell_then_close_alerts_with_actual_net(tmp_path):
    clock = Clock(T0 + 2)
    fl = [fill("b1", "no", 5, 0.78, 0.09, T0)]
    positions = [{"ticker": TK, "position_fp": "-5.00"}]
    sy, rec, ob = syncer(tmp_path, account_routes(fl, lambda: positions), clock)
    sy.tick()
    fl.append(fill("s1", "yes", 2, 0.64, 0.02, T0 + 60))
    positions[0]["position_fp"] = "-3"
    clock.t = T0 + 61
    sy.tick()
    clock.t = T0 + 62                     # past the 1.5 s order-settle window
    sy.tick()
    fl.append(fill("s2", "yes", 3, 0.64, 0.03, T0 + 80))
    positions.clear()
    clock.t = T0 + 81
    sy.tick()
    clock.t = T0 + 82
    sy.tick()
    n = notices(ob)
    assert [k for k, _, _ in n] == ["REAL_FILL", "REAL_FILL", "REAL_CLOSED"]
    assert n[1][2].splitlines() == [f"💵 SOLD: DOWN · TIME: {sa.local_time(T0 + 60)}",
                                    "PRICE: 36¢ × 2 · NET +$0.22 (PROFIT, after fees)",   # 2*(.36-.22)-.02-.036
                                    "BTC 15M closes 1:30:00 PM MST · 3 left"]
    assert n[2][2].splitlines() == [f"💵 SOLD: DOWN · TIME: {sa.local_time(T0 + 80)}",
                                    "PRICE: 36¢ × 3 · NET +$0.34 (PROFIT, after fees)",
                                    "BTC 15M closes 1:30:00 PM MST · POSITION CLOSED · total +$0.56"]
    st = sy.state(clock.t)
    assert st["open"] == [] and st["closed"][0]["realized"] == pytest.approx(5 * 0.14 - 0.09 - 0.05)


def test_old_fills_rebuild_state_but_are_not_alerted(tmp_path):
    clock = Clock(T0 + 3600)
    sy, _, ob = syncer(tmp_path, account_routes([fill("old", "yes", 1, 0.5, 0.02, T0)]), clock)
    sy.tick()
    assert sy.state(clock.t)["open"][0]["qty"] == 1 and notices(ob) == []
    assert sy.store.db.execute("SELECT notified FROM events").fetchone()[0] == 0


def test_permission_denied_and_rate_limit_back_off(tmp_path):
    clock = Clock(T0)
    routes = account_routes([])
    routes["/trade-api/v2/portfolio/fills"] = (403, {})
    sy, rec, _ = syncer(tmp_path, routes, clock)
    sy.tick()
    assert sy.status == "PERMISSION_DENIED" and sy.health(clock.t) == "PERMISSION_DENIED"
    routes["/trade-api/v2/portfolio/fills"] = (429, {})
    sy.status, sy.next["scope"] = "READ_ONLY_VERIFIED", 1e18
    sy.next["fills"] = 0
    clock.t = sy.retry_at
    n = len(rec.calls)
    sy.tick()
    assert sy.backoff >= 2 and "rate limited" in sy.errors[-1]
    sy.tick()                                   # inside the backoff window: no new request at all
    assert len(rec.calls) == n + 1


def test_stale_account_sync_is_reported_once_and_recovery_once():
    w = sa.OutageWatch()
    events = [w.update(T0 + k, True, "fills read 30 s ago") for k in range(0, 40)]       # 40 s outage
    sent = [e for e in events if e]
    assert len(sent) == 1 and sent[0][0] == f"ACCOUNT_STALE|{int(T0)}" and "DATA STALE" in sent[0][1]
    flap = [w.update(T0 + 40 + k, k % 3 == 0, "x") for k in range(30)]                    # flapping: no new notices
    assert not any(flap)
    rec = [w.update(T0 + 70 + k, False) for k in range(15)]
    assert [e[0].split("|")[0] for e in rec if e] == ["ACCOUNT_RECOVERED"]


def test_heartbeat_is_not_data_freshness():
    st = {"status": "READ_ONLY_VERIFIED", "health": "CONNECTED", "last_ok": {"fills": T0 - 30, "positions": T0 - 1}}
    assert sa.data_freshness(st, T0, worker_tick_at=T0 - 0.5)[0] == "STALE"        # alive, but fills too old
    st["last_ok"]["fills"] = T0 - 1
    assert sa.data_freshness(st, T0, worker_tick_at=T0 - 0.5) == ("CONNECTED", None)
    assert sa.data_freshness(st, T0, worker_tick_at=T0 - 20) == ("STALE", "account polling stalled")


def test_reconciliation_waits_for_a_fresh_snapshot_then_flags_mismatch_and_settlement(tmp_path):
    clock = Clock(T0 + 2)
    sy, _, _ = syncer(tmp_path, account_routes([fill("b1", "yes", 3, 0.4, 0.03, T0)], [{"ticker": TK, "position_fp": "2.00"}]), clock)
    sy.tick()
    assert sy.state(clock.t)["open"][0]["reconciliation"] == "PENDING"     # snapshot not newer than fill + 2 s
    clock.t += 6
    sy.tick()
    assert sy.state(clock.t)["open"][0]["reconciliation"].startswith("MISMATCH")
    sy.account_positions = {}
    clock.t = sa.market_close_ts(TK) + 10
    assert sy.state(clock.t)["open"][0]["reconciliation"] == "AWAITING_SETTLEMENT"


def test_missing_credentials_file(tmp_path):
    assert sa.read_env_file(tmp_path / "none.env") is None


# ------------------------------------------------------------------------------------------- engine (monitoring)
OPEN = sa.market_close_ts(TK) - 900


def quote(ub, ua, size=100):
    return {"ub": ub, "ua": ua, "ubs": size, "uas": size, "db": round(1 - ua, 4), "da": round(1 - ub, 4),
            "dbs": size, "das": size, "up_bid_depth5": size, "down_bid_depth5": size}


def engine_at(tmp_path, t, ub=0.40, size=100):
    e = ss.Engine(ss.Ledger(tmp_path / "l.sqlite3"))
    e.outbox = sn.Outbox(tmp_path / "n.sqlite3")
    e.new_market({"ticker": TK, "opens": OPEN, "closes": OPEN + 900, "strike": 100000.0}, OPEN)
    tt = 0.0
    while tt <= t:
        e.add_row(OPEN + tt, quote(ub, round(ub + 0.02, 2), size), 100000, OPEN + tt - 0.5)
        tt += 2
    return e


_MTIME = [1_700_000_000_000_000_000]


def account_file(tmp_path, ts, open_, health_ts=None):
    path = tmp_path / "account_state.json"
    path.write_text(json.dumps({
        "updated_at": ts if health_ts is None else health_ts, "health": "CONNECTED", "status": "READ_ONLY_VERIFIED",
        "last_ok": {"fills": ts, "positions": ts}, "open": open_, "closed": []}))
    _MTIME[0] += 1_000_000_000                # each rewrite gets a distinct mtime (coarse Windows clocks repeat it)
    import os
    os.utime(path, ns=(_MTIME[0], _MTIME[0]))


def cyc(side="UP", qty=5.0, avg=0.40, fees=0.09, opened=None, recon="RECONCILED"):
    return {"cycle_id": f"{TK}:b1", "ticker": TK, "side": side, "status": "OPEN", "qty": qty, "avg_entry": avg,
            "open_entry_fees": fees, "opened_at": opened if opened is not None else OPEN + 100,
            "market_closes_at": OPEN + 900, "reconciliation": recon, "events": []}


def view(e, tmp_path, ts):
    return e.real_positions(ts, home=tmp_path)


@pytest.mark.parametrize("bid,state,level", [(0.40, "HOLD", "hold"), (0.50, "EXIT WATCH", "exit"),
                                             (0.25, "EXIT WATCH", "risk"), (0.35, "RISK LIMIT APPROACHING", "risk")])
def test_engine_states_from_confirmed_entry_and_live_bid(tmp_path, bid, state, level):
    e = engine_at(tmp_path, 300, ub=bid)
    account_file(tmp_path, OPEN + 300, [cyc()])
    v = view(e, tmp_path, OPEN + 300)["positions"][0]
    assert (v["state"], v["level"]) == (state, level)
    assert v["net_est"] == pytest.approx(5 * (bid - 0.40) - 0.09 - ss.sc.fee(bid, 5))
    assert v["bid"] == bid


def test_engine_down_side_uses_down_bid(tmp_path):
    e = engine_at(tmp_path, 300, ub=0.40)          # DOWN bid = 1 - UP ask = 0.58
    account_file(tmp_path, OPEN + 300, [cyc(side="DOWN", avg=0.45)])
    v = view(e, tmp_path, OPEN + 300)["positions"][0]
    assert v["bid"] == 0.58 and v["state"] == "EXIT WATCH" and "target" in v["reason"]


def test_time_and_end_of_market_outrank_hold(tmp_path):
    e = engine_at(tmp_path, 820)
    account_file(tmp_path, OPEN + 820, [cyc()])
    assert view(e, tmp_path, OPEN + 820)["positions"][0]["state"] == "TIME RUNNING OUT"
    e = engine_at(tmp_path / "b", 874) if (tmp_path / "b").mkdir() is None else None
    account_file(tmp_path / "b", OPEN + 874, [cyc()])
    v = view(e, tmp_path / "b", OPEN + 874)["positions"][0]
    assert v["state"] == "EXIT WATCH" and v["level"] == "risk"


def test_stale_quote_stale_account_no_bid_and_mismatch_never_fabricate(tmp_path):
    e = engine_at(tmp_path, 300)
    account_file(tmp_path, OPEN + 330, [cyc()])
    v = view(e, tmp_path, OPEN + 330)["positions"][0]          # last quote 30 s old
    assert v["state"] == "DATA STALE" and v["net_est"] is None and v["bid"] is None
    account_file(tmp_path, OPEN + 300, [cyc()], health_ts=OPEN + 200)
    assert view(e, tmp_path, OPEN + 300)["health"] == "SERVICE DOWN"
    assert view(e, tmp_path, OPEN + 300)["positions"][0]["state"] == "DATA STALE"
    account_file(tmp_path, OPEN + 300, [cyc(recon="MISMATCH (account 2 vs fills 5)")])
    v = view(e, tmp_path, OPEN + 300)["positions"][0]
    assert v["state"] == "CHECK POSITION" and v["net_est"] is None
    e2 = engine_at(tmp_path / "c", 300, ub=0.40) if (tmp_path / "c").mkdir() is None else None
    e2.rows[-1]["ub"] = None
    account_file(tmp_path / "c", OPEN + 300, [cyc()])
    assert view(e2, tmp_path / "c", OPEN + 300)["positions"][0]["state"] == "NO BID"


def test_other_market_awaiting_settlement_and_no_paper_mixing(tmp_path):
    e = engine_at(tmp_path, 300)
    other = dict(cyc(), ticker="KXBTC15M-26NOV301515-15", market_closes_at=OPEN, cycle_id="old")
    account_file(tmp_path, OPEN + 300, [other])
    v = view(e, tmp_path, OPEN + 300)["positions"][0]
    assert v["state"] == "AWAITING SETTLEMENT"
    assert e.positions == {} and e.ledger.db.execute("SELECT COUNT(*) FROM events WHERE book='account'").fetchone()[0] == 0


def test_alerts_dedup_and_hold_does_not_spam(tmp_path):
    e = engine_at(tmp_path, 300, ub=0.42)
    for k in range(60):                                   # 2 minutes of evaluations in the same state
        account_file(tmp_path, OPEN + 300, [cyc()])
        view(e, tmp_path, OPEN + 300 + k * 0.0)
    holds = e.outbox.db.execute("SELECT text FROM notices WHERE kind='REAL_HOLD'").fetchall()
    assert len(holds) == 1 and holds[0][0].startswith("🟡 HOLD UP — 42¢")
    e.rows[-1]["ub"] = 0.50
    for _ in range(5):
        view(e, tmp_path, OPEN + 300)
    ex = e.outbox.db.execute("SELECT text FROM notices WHERE kind='REAL_EXIT'").fetchall()
    assert len(ex) == 1 and ex[0][0].startswith("🔴 EXIT WATCH UP — 50¢")
    assert "you hold 5 @ 40¢" in ex[0][0] and "Estimated net profit available · Manual decision" in ex[0][0]


def test_no_account_service_shows_not_installed(tmp_path):
    e = engine_at(tmp_path, 10)
    v = view(e, tmp_path, OPEN + 10)
    assert v["health"] == "NOT_INSTALLED" and v["positions"] == []


def test_partial_poll_recovers_saved_fill_after_later_endpoint_429(tmp_path):
    clock = Clock(T0 + 2)
    fills = [fill("first", "yes", 2, .50, .04, T0)]
    positions = [{"ticker": TK, "position_fp": "2"}]
    routes = account_routes(fills, lambda: positions)
    later = "/trade-api/v2/portfolio/settlements"
    sy, rec, _ = syncer(tmp_path, routes, clock)
    sy.tick()
    assert sy.state(clock.t)["open"][0]["qty"] == 2
    fills.append(fill("add", "yes", 1, .50, .02, T0 + 30))
    positions[0]["position_fp"] = "3"
    orig = routes[later]
    routes[later] = (429, {})
    clock.t = T0 + 32
    sy.tick()
    assert len(sy.store.fills()) == 2 and sy.state(clock.t)["health"] == "STALE"
    count = len(rec.calls)
    clock.t += 1
    sy.tick()
    assert len(rec.calls) == count
    routes[later] = orig
    clock.t += 6
    sy.tick()
    assert sy.state(clock.t)["open"][0]["qty"] == 3
    assert sy.state(clock.t)["health"] == "CONNECTED"


def test_missing_historical_fills_expose_unmatched_inventory_without_basis(tmp_path):
    clock = Clock(T0)
    sy, _, ob = syncer(tmp_path, account_routes([], [{"ticker": TK, "position_fp": "-2"}]), clock)
    sy.tick()
    [position] = sy.state(clock.t)["open"]
    assert position["side"] == "DOWN" and position["qty"] == 2
    assert position["avg_entry"] is None and position["reconciliation"].startswith("MISMATCH")
    assert not notices(ob)


def test_key_binding_refuses_reuse_by_other_key_or_subaccount(tmp_path):
    path = tmp_path / "account.sqlite3"
    original = sa.Store(path)
    assert original.bind(KEY, 2)
    assert original.add_fill(fill("old", "yes", 1, .50, .02, T0), T0)
    reopened = sa.Store(path)
    assert reopened.bind(KEY, 2)
    assert not reopened.bind("different", 2)
    assert not reopened.bind(KEY, 0)
    assert reopened.fills()[0]["fill_id"] == "old"


@pytest.mark.parametrize("page", [{"fills": []}, {"fills": [], "cursor": []}, {"fills": [None], "cursor": ""}])
def test_incomplete_pagination_is_not_an_authoritative_empty_result(page):
    path = "/trade-api/v2/portfolio/fills"
    route = Recorder({path: (200, page)})
    with pytest.raises(sa.AccountError, match="pagination cursor|malformed records"):
        sa.ReadOnlyTransport(KEY, lambda _: "test-signature", opener=route).pages(path, "fills")


def test_dst_ambiguous_or_nonexistent_ticker_time_is_unknown():
    assert sa.market_close_ts("KXBTC15M-26NOV010115-15") is None
    assert sa.market_close_ts("KXBTC15M-26MAR080215-15") is None
    before = sa.market_close_ts("KXBTC15M-26MAR071515-15")
    after = sa.market_close_ts("KXBTC15M-26MAR081515-15")
    assert after - before == 23 * 3600


def test_real_assessment_requires_reconciliation_and_full_bid_size(tmp_path):
    e = engine_at(tmp_path, 300, ub=.65, size=1)
    assert e.assess_real(cyc(recon="PENDING"), OPEN + 300, ss.REAL_DEFAULTS, "CONNECTED")["state"] == "UNKNOWN"
    thin = e.assess_real(cyc(), OPEN + 300, ss.REAL_DEFAULTS, "CONNECTED")
    assert thin["state"] == "NO BID" and thin["net_est"] is None
    assert thin["full_size_bid"] is False


def test_settlement_conflict_withholds_closed_score_and_preserves_original(tmp_path):
    store = sa.Store(tmp_path / "a.sqlite3")
    end = sa.market_close_ts(TK)
    from datetime import datetime, timezone
    stamp = datetime.fromtimestamp(end + 1, timezone.utc).isoformat()
    first = {"ticker": TK, "market_result": "yes", "settled_time": stamp}
    assert store.add_settlement(first, end + 2)
    assert store.settlements()[TK]["market_result"] == "yes"
    assert store.add_settlement(dict(first, market_result="no"), end + 3)
    assert store.settlements() == {} and TK in store.quarantined_tickers()
    assert store.db.execute("SELECT market_result FROM settlements").fetchone()[0] == "yes"


def test_position_snapshot_mismatch_defers_a_new_fill_notice(tmp_path):
    clock = Clock(T0)
    positions = []
    sy, _, ob = syncer(tmp_path, account_routes([fill("b", "no", 2, .55, .02, T0)], lambda: positions), clock)
    sy.tick()
    assert notices(ob) == []
    positions.append({"ticker": TK, "position_fp": "-2"})
    clock.t += 6
    sy.tick()
    assert [kind for kind, _, _ in notices(ob)] == ["REAL_FILL"]


def test_duplicate_credential_metadata_never_permits_portfolio_reads(tmp_path):
    clock = Clock(T0)
    routes = account_routes([])
    routes["/trade-api/v2/api_keys"] = (200, {"api_keys": [
        {"id": KEY, "scopes": ["read"]}, {"api_key_id": KEY, "scopes": ["read", "write"]},
    ]})
    sy, recorder, _ = syncer(tmp_path, routes, clock)
    sy.tick()
    assert sy.status == "SCOPE_UNVERIFIED"
    assert [url for _, url, _ in recorder.calls] == ["/trade-api/v2/api_keys"]


def test_future_fill_cannot_advance_checkpoint(tmp_path):
    store = sa.Store(tmp_path / "a.sqlite3")
    assert not store.add_fill(fill("future", "no", 2, .55, .02, T0 + 100), T0)
    assert store.latest_fill_ts() is None
    assert TK in store.quarantined_tickers()


def test_partial_sale_suppresses_old_hold_before_queueing_fact(tmp_path):
    clock = Clock(T0)
    fills = [fill("first", "yes", 2, .50, .04, T0)]
    positions = [{"ticker": TK, "position_fp": "2"}]
    sy, _, ob = syncer(tmp_path, account_routes(fills, lambda: positions), clock)
    sy.tick()
    [position] = sy.state(clock.t)["open"]
    ob.queue(T0 + 1, "REAL_HOLD", "old-advice", "HOLD", ticker=TK,
             position_id=position["cycle_id"], book="account", expires_at=T0 + 9)
    fills.append(fill("partial", "no", 1, .55, .02, T0 + 2))
    positions[0]["position_fp"] = "1"
    clock.t += 5
    sy.tick()
    row = ob.db.execute("SELECT status FROM notices WHERE dedup_key='old-advice'").fetchone()
    assert row == ("POSITION_CHANGED_NOT_SENT",)
    assert notices(ob)[-1][2].startswith("💵 SOLD: UP")


def test_invalid_account_state_snapshot_fails_closed(tmp_path):
    engine = engine_at(tmp_path, 300)
    path = tmp_path / "account_state.json"
    path.write_text(json.dumps({"health": "CONNECTED", "updated_at": "not a time", "open": [cyc()]}))
    invalid = view(engine, tmp_path, OPEN + 300)
    assert invalid["health"] == "SERVICE DOWN" and not invalid["positions"]
    account_file(tmp_path, OPEN + 305, [cyc()])
    future = view(engine, tmp_path, OPEN + 300)
    assert future["health"] == "SERVICE DOWN" and future["positions"][0]["net_est"] is None


def test_429_on_second_page_never_commits_the_first_page_as_complete(tmp_path):
    from urllib.parse import parse_qs, urlsplit

    clock = Clock(T0)
    path = "/trade-api/v2/portfolio/fills"
    routes = account_routes([], [{"ticker": TK, "position_fp": "2"}])
    sync, recorder, _ = syncer(tmp_path, routes, clock)
    failed = True

    def request(host, url, headers):
        if urlsplit(url).path != path:
            return recorder(host, url, headers)
        if "cursor" not in parse_qs(urlsplit(url).query):
            return 200, json.dumps({"fills": [fill("a", "yes", 1, .50, .02, T0)], "cursor": "page-2"})
        if failed:
            return 429, "{}"
        return 200, json.dumps({"fills": [fill("b", "yes", 1, .50, .02, T0)], "cursor": ""})

    sync.transport = sa.ReadOnlyTransport(KEY, lambda _: "test-signature", opener=request)
    sync.tick()
    assert sync.store.fills() == []
    assert sync.state(clock.t)["health"] == "STALE"
    failed = False
    clock.t = sync.retry_at
    sync.tick()
    assert {f["fill_id"] for f in sync.store.fills()} == {"a", "b"}
    assert sync.state(clock.t)["open"][0]["qty"] == 2


def test_private_transport_refuses_a_different_host():
    with pytest.raises(sa.AccountError, match="API host"):
        sa.ReadOnlyTransport(KEY, lambda _: pytest.fail("unexpected signer call"), host="test.invalid")


def test_replay_recovers_a_notice_when_outbox_temporarily_unavailable(tmp_path, monkeypatch):
    import sqlite3
    clock = Clock(T0)
    sy, _, ob = syncer(tmp_path, account_routes([fill("a", "no", 1, .55, .02, T0)],
                                                [{"ticker": TK, "position_fp": "-1"}]), clock)
    enqueue = ob.queue

    def unavailable(*args, **kwargs):
        raise sqlite3.OperationalError("fixture locked")

    monkeypatch.setattr(ob, "queue", unavailable)
    sy.tick()
    assert sy.store.db.execute("SELECT COUNT(*) FROM events").fetchone() == (0,)
    monkeypatch.setattr(ob, "queue", enqueue)
    clock.t += 6
    sy.tick()
    sy.rebuild(clock.t)
    assert len(notices(ob)) == 1
    assert sy.store.db.execute("SELECT notified FROM events").fetchone() == (1,)
    assert ob.db.execute("SELECT expires_at FROM notices").fetchone() == (T0 + sa.NOTIFY_MAX_FILL_AGE_S,)


def test_authenticated_fixture_to_dashboard_exit_and_final_pnl(tmp_path):
    clock = Clock(OPEN + 300)
    broker_fills = [fill("a", "no", 2, .78, .04, clock.t)]
    positions = [{"ticker": TK, "position_fp": "-2"}]
    sync, _, outbox = syncer(tmp_path, account_routes(broker_fills, lambda: positions), clock)
    sync.tick()
    clock.t += 6
    sync.tick()
    engine = engine_at(tmp_path, 306, ub=.45)
    engine.outbox = outbox
    sa.write_state(sync.state(clock.t), tmp_path / ss.ACCOUNT_STATE)
    [shown] = view(engine, tmp_path, clock.t)["positions"]
    assert shown["side"] == "DOWN" and shown["qty"] == 2 and shown["state"] == "EXIT WATCH"
    assert shown["net_est"] == pytest.approx(2 * (shown["bid"] - .22) - .04 - ss.sc.fee(shown["bid"], 2))

    clock.t += 10
    broker_fills.append(fill("b", "yes", 1, .60, .02, clock.t))
    positions[0]["position_fp"] = "-1"
    sync.tick()
    assert sync.state(clock.t)["open"][0]["qty"] == 1
    clock.t += 10
    broker_fills.append(fill("c", "yes", 1, .58, .02, clock.t))
    positions.clear()
    sync.tick()
    clock.t += 2                          # past the 1.5 s order-settle window
    sync.tick()
    sa.write_state(sync.state(clock.t), tmp_path / ss.ACCOUNT_STATE)
    snapshot = view(engine, tmp_path, clock.t)
    assert snapshot["positions"] == []
    [closed] = snapshot["closed"]
    assert closed["realized"] == pytest.approx(.30)
    assert engine.positions == {}
    assert [kind for kind, _, _ in notices(outbox)].count("REAL_CLOSED") == 1


def test_backfill_that_changes_cycle_id_does_not_reannounce_the_same_fill(tmp_path):
    clock = Clock(T0)
    fills = [fill("later", "yes", 1, .40, .02, T0)]
    positions = [{"ticker": TK, "position_fp": "1"}]
    sync, _, outbox = syncer(tmp_path, account_routes(fills, lambda: positions), clock)
    sync.tick()
    # An older fill appears after the first complete poll. The previously announced
    # fill now belongs to a different cycle and is classified as BUY_ADD.
    fills.append(fill("earlier", "yes", 1, .50, .02, T0 - 10))
    positions[0]["position_fp"] = "2"
    clock.t += 6
    sync.tick()
    [position] = sync.state(clock.t)["open"]
    assert position["avg_entry"] == .45
    assert len(notices(outbox)) == 2
    assert sum("BOUGHT: UP" in text and "ENTRY: 40¢" in text for _, _, text in notices(outbox)) == 1


def test_mountain_time_follows_daylight_saving_and_differs_from_market_elapsed():
    import scalp_notify as sn
    from datetime import datetime, timezone
    winter = datetime(2026, 12, 1, 21, 11, 40, tzinfo=timezone.utc).timestamp()
    summer = datetime(2026, 7, 1, 20, 11, 40, tzinfo=timezone.utc).timestamp()
    for f in (sa.local_time, sn.local_time):
        assert f(winter) == "2:11:40 PM MST" and f(summer) == "2:11:40 PM MDT"
    # DST boundaries 2026: starts Sun Mar 8 02:00 MST, ends Sun Nov 1 02:00 MDT
    assert sn.local_time(datetime(2026, 3, 8, 8, 59, 59, tzinfo=timezone.utc).timestamp()) == "1:59:59 AM MST"
    assert sn.local_time(datetime(2026, 3, 8, 9, 0, 0, tzinfo=timezone.utc).timestamp()) == "3:00:00 AM MDT"
    assert sn.local_time(datetime(2026, 11, 1, 7, 59, 59, tzinfo=timezone.utc).timestamp()) == "1:59:59 AM MDT"
    assert sn.local_time(datetime(2026, 11, 1, 8, 0, 0, tzinfo=timezone.utc).timestamp()) == "1:00:00 AM MST"
    tk = "KXBTC15M-26DEC011630-30"          # closes 16:30 ET = 21:30 UTC = 2:30 PM MST; opened 2:15 PM MST
    assert sn.market_label(tk) == "BTC 15M closes 2:30:00 PM MST" == sa.market_label(tk)
    assert sn.market_elapsed(winter, tk) == "ELAPSED 0:00 / 15:00"   # 21:11:40 is before this market opened
    assert sn.market_elapsed(datetime(2026, 12, 1, 21, 26, 40, tzinfo=timezone.utc).timestamp(), tk) == \
        "ELAPSED 11:40 / 15:00"
    summer_tk = "KXBTC15M-26JUL011630-30"   # 16:30 EDT = 20:30 UTC = 2:30 PM MDT
    assert sn.market_label(summer_tk) == "BTC 15M closes 2:30:00 PM MDT"


def test_losing_sale_is_never_called_profit():
    c = {"side": "UP", "ticker": TK, "realized": -0.30, "avg_entry": 0.5}
    ev = {"ts": T0, "price": 0.44, "qty": 5, "realized": -0.30, "qty_after": 0}
    text = sa.fill_message("SELL_CLOSE", c, ev, T0)
    assert "NET -$0.30 (LOSS, after fees)" in text and "PROFIT" not in text


def live_fill(fid, action, contract, count, yes_price, fee, ts, ticker=TK):
    """Field shape of live Kalshi fills: side/outcome_side = contract the fill added, book_side mirrors it, action
    describes the order. Values are synthetic."""
    yes = Decimal(str(yes_price))
    return {"fill_id": fid, "trade_id": fid, "order_id": "o-" + fid, "ticker": ticker, "market_ticker": ticker,
            "action": action, "side": contract, "outcome_side": contract,
            "book_side": "bid" if contract == "yes" else "ask", "count_fp": f"{count:.2f}",
            "yes_price_dollars": f"{yes:.4f}", "no_price_dollars": f"{1 - yes:.4f}", "fee_cost": f"{fee:.6f}",
            "is_taker": True, "ts": int(ts), "exchange_index": 0, "subaccount_number": 0}


def test_live_fill_semantics_reproduce_settlement_style_holdings_and_costs():
    """Synthetic sequence with the live field semantics: side/outcome_side = contract added, action describes the
    order. Expected yes/no counts and costs are computed by hand, as Kalshi's settlement record reports them."""
    raws = [live_fill("f1", "buy", "yes", 10, 0.30, 0.15, T0), live_fill("f2", "buy", "yes", 5, 0.10, 0.04, T0 + 60),
            live_fill("f3", "sell", "no", 15, 0.40, 0.25, T0 + 120), live_fill("f4", "buy", "no", 40, 0.90, 0.25, T0 + 180)]
    fs = [sa.normalize_fill(r) for r in raws]
    yes = sum(f["count"] for f in fs if f["outcome"] == "yes")
    no = sum(f["count"] for f in fs if f["outcome"] == "no")
    assert (yes, no) == (Decimal("15"), Decimal("55"))
    assert sum(f["count"] * f["yes_price"] for f in fs if f["outcome"] == "yes") == Decimal("3.5")     # 10*.30+5*.10
    assert sum(f["count"] * f["no_price"] for f in fs if f["outcome"] == "no") == Decimal("13.0")      # 15*.60+40*.10
    c = sa.build_positions([dict(f, received_at=f["exchange_ts"] + 1) for f in fs])
    assert sum(x["qty"] * (1 if x["side"] == "UP" else -1) for x in c if x["status"] == "OPEN") == Decimal("-40")


def test_sell_that_closes_a_position_nets_to_flat():
    """'sell yes' after buying NO closes the NO position (it adds YES at the YES price, netted against NO)."""
    fs = [sa.normalize_fill(live_fill("a", "buy", "no", 2, 0.30, 0.01, T0)),
          sa.normalize_fill(live_fill("b", "sell", "yes", 2, 0.05, 0.002, T0 + 100))]
    c = sa.build_positions([dict(f, received_at=f["exchange_ts"] + 1) for f in fs])[0]
    assert c["side"] == "DOWN" and c["status"] == "CLOSED"
    assert c["realized"] == Decimal("2") * (Decimal("0.95") - Decimal("0.70")) - Decimal("0.01") - Decimal("0.002")


def test_fill_with_conflicting_contract_fields_is_quarantined():
    raw = live_fill("x", "sell", "yes", 1, 0.5, 0.01, T0)
    for bad in (dict(raw, side="no"), dict(raw, book_side="ask"), dict(raw, outcome_side=None, side=None, book_side=None)):
        with pytest.raises(sa.AccountError):
            sa.normalize_fill(bad)


def test_fills_quarantined_by_the_old_rule_are_resolved_without_alerts(tmp_path):
    import hashlib
    st = sa.Store(tmp_path / "a.sqlite3")
    st.add_fill(live_fill("a", "buy", "no", 2, 0.30, 0.01, T0), T0 + 1)
    old = live_fill("b", "sell", "yes", 2, 0.05, 0.002, T0 + 100)
    blob = json.dumps(old, sort_keys=True, default=str)
    st.db.execute("INSERT INTO quarantine VALUES(?,?,?,?)", (hashlib.sha256(blob.encode()).hexdigest(),
                                                             "canonical and legacy fill direction disagree", T0 + 101, blob))
    assert TK in st.quarantined_tickers()
    st2 = sa.Store(tmp_path / "a.sqlite3")          # restart runs the one-time re-check
    assert TK not in st2.quarantined_tickers()
    assert st2.db.execute("SELECT COUNT(*) FROM quarantine").fetchone()[0] == 1       # original row kept
    assert sa.build_positions(st2.fills())[0]["status"] == "CLOSED"


def test_check_position_for_a_closed_market_never_reaches_telegram(tmp_path):
    e = engine_at(tmp_path, 300)
    e.outbox = sn.Outbox(tmp_path / "n.sqlite3")
    old = cyc(recon="MISMATCH (a fill record for this market was quarantined)")
    old_closed = dict(old, ticker="KXBTC15M-26NOV291530-30", cycle_id="old", market_closes_at=OPEN - 86400)
    live = dict(old, cycle_id="live", market_closes_at=OPEN + 900)
    for c in (old_closed, live):
        v = e.assess_real(c, OPEN + 300, {"target": 0.05, "risk_limit": 0.10}, "CONNECTED")
        assert v["state"] == "CHECK POSITION"            # still shown on the dashboard
        e.real_notify(v, OPEN + 300)
    keys = [k for (k,) in e.outbox.db.execute("SELECT dedup_key FROM notices WHERE kind='REAL_RISK'")]
    assert len(keys) == 1 and "|live|" in keys[0]


def test_slow_kalshi_requests_never_stop_the_heartbeat(tmp_path, monkeypatch):
    """The real run() loop with a fake Kalshi endpoint that takes 3 s per request: the heartbeat keeps writing every
    ~0.5 s while the worker waits, and data freshness is reported separately from the heartbeat."""
    import threading
    import time as _t
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    pem = tmp_path / "k.pem"
    pem.write_bytes(Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM,
                                                               serialization.PrivateFormat.PKCS8,
                                                               serialization.NoEncryption()))
    pem.chmod(0o600)
    env = tmp_path / "ro.env"
    env.write_text(f"KALSHI_READONLY_KEY_ID=test-key\nKALSHI_READONLY_KEY_FILE={pem}\n")
    env.chmod(0o600)
    monkeypatch.setattr(sa, "HOME", tmp_path)
    original_read = sa.read_env_file
    monkeypatch.setattr(sa, "read_env_file", lambda path=None: original_read(env))
    rec = Recorder(account_routes([], []))

    def slow(host, url, headers):
        _t.sleep(3.0)
        return rec(host, url, headers)

    real = sa.ReadOnlyTransport
    monkeypatch.setattr(sa, "ReadOnlyTransport", lambda key_id, signer: real(key_id, signer, opener=slow))
    threading.Thread(target=sa.run, daemon=True).start()
    seen = []
    t_end = _t.time() + 5.0
    while _t.time() < t_end:
        try:
            s = json.loads((tmp_path / "account_state.json").read_text())
            seen.append((_t.time(), s["heartbeat_at"], s.get("worker_tick_at")))
        except (OSError, ValueError, KeyError):
            pass
        _t.sleep(0.1)
    beats = sorted({b for _, b, _ in seen})
    assert len(beats) >= 6 and max(b - a for a, b in zip(beats, beats[1:])) < 1.5   # heartbeat never blocked
    # the worker was stuck in its first 3 s request (no completed tick yet) while the heartbeat kept writing
    early = [w for t, b, w in seen if b - seen[0][1] < 2.5]
    assert early and all(w is None for w in early)
    final = json.loads((tmp_path / "account_state.json").read_text())
    assert final["health"] != "CONNECTED" or final["data_age_s"]["fills"] is not None   # never "fresh" without data
    assert all(u.split("?")[0] in sa.ALLOWED_GET for _, u, _ in rec.calls)            # still GET-only


def test_partial_fills_of_one_order_send_one_notice(tmp_path):
    clock = Clock(T0 + 2)
    fl = [fill("b1", "no", 5, 0.78, 0.09, T0, order_id="buy-1"), fill("b2", "no", 3, 0.77, 0.05, T0, order_id="buy-1")]
    positions = [{"ticker": TK, "position_fp": "-8.00"}]
    sy, rec, ob = syncer(tmp_path, account_routes(fl, lambda: positions), clock)
    sy.tick()
    n = notices(ob)
    assert [k for k, _, _ in n] == ["REAL_FILL"]
    assert n[0][2].splitlines()[2].startswith("ENTRY: 22.4¢ avg · CONTRACTS: 8 (2 fills) · INVESTED: $1.93")
    # one closing order executed as two fills -> ONE sale notice with the total net after fees
    fl += [fill("s1", "yes", 6, 0.64, 0.05, T0 + 60, order_id="sell-1"),
           fill("s2", "yes", 2, 0.63, 0.02, T0 + 60, order_id="sell-1")]
    positions.clear()
    clock.t = T0 + 61
    sy.tick()
    clock.t = T0 + 62                     # past the 1.5 s order-settle window
    sy.tick()
    n = notices(ob)
    assert [k for k, _, _ in n] == ["REAL_FILL", "REAL_CLOSED"]
    lines = n[1][2].splitlines()
    assert lines[0].startswith("💵 SOLD: DOWN · TIME:")
    assert lines[1].startswith("PRICE: 36.2¢ avg × 8 (2 fills) · NET +$") and "(PROFIT, after fees)" in lines[1]
    assert lines[2].endswith("POSITION CLOSED")
    st = sy.state(clock.t)
    assert st["open"] == [] and float(st["closed"][-1]["realized"]) == pytest.approx(
        6 * 0.36 + 2 * 0.37 - (5 * 0.22 + 3 * 0.23) - 0.09 - 0.05 - 0.05 - 0.02)


def test_final_five_minute_call_format():
    from datetime import datetime, timezone
    tk = "KXBTC15M-26DEC011915-15"                         # closes 19:15 ET = 00:15 UTC = 5:15 PM MST
    at = datetime(2026, 12, 2, 0, 10, 1, tzinfo=timezone.utc).timestamp()
    msg = sn.final5_call(tk, "DOWN", 0.93, at, {"n": 41, "correct": 38})
    assert msg.splitlines() == ["🎯 FINAL 5-MINUTE CALL", "Time: 5:10:01 PM MST", "Direction: DOWN",
                                "Kalshi-implied: 93%", "Historical accuracy at this level: 93% (n=41)",
                                "Market closes: 5:15:00 PM MST", "Research only · manual trading only"]
    few = sn.final5_call(tk, "UP", 0.61, at, {"n": 7, "correct": 6})
    assert "Calibrated confidence: not enough history yet" in few and "Historical accuracy" not in few
    wait = sn.final5_call(tk, "WAIT", None, at)
    assert "Confidence" not in wait and "Direction: WAIT" in wait


def test_partial_fills_of_one_order_across_two_polls_send_one_notice(tmp_path):
    clock = Clock(T0 + 2)
    fl = [fill("b1", "no", 5, 0.78, 0.09, T0, order_id="buy-1")]
    positions = [{"ticker": TK, "position_fp": "-5.00"}]
    sy, rec, ob = syncer(tmp_path, account_routes(fl, lambda: positions), clock)
    sy.tick()
    clock.t += 2
    sy.tick()
    assert [k for k, _, _ in notices(ob)] == ["REAL_FILL"]
    fl.append(fill("s1", "yes", 3, 0.64, 0.03, T0 + 60, order_id="sell-1"))     # first part of the closing order
    positions[0]["position_fp"] = "-2.00"
    clock.t = T0 + 60.5
    sy.tick()
    assert len(notices(ob)) == 1                                                 # held: the order may continue
    fl.append(fill("s2", "yes", 2, 0.64, 0.02, T0 + 61, order_id="sell-1"))     # second part, next poll
    positions.clear()
    clock.t = T0 + 61.5
    sy.tick()
    for k in range(4):
        clock.t += 0.5
        sy.tick()
    n = notices(ob)
    assert [k for k, _, _ in n] == ["REAL_FILL", "REAL_CLOSED"]
    assert "36¢ avg × 5 (2 fills)" in n[1][2] and "POSITION CLOSED" in n[1][2]
    for k in range(10):                                                          # no duplicates afterwards
        clock.t += 1
        sy.tick()
    assert len(notices(ob)) == 2
