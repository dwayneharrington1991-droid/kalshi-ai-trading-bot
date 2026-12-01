import sqlite3
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from scalp_horizons import HorizonJournal, Quote, btc_momentum, labels, samples, scoreboard
from research_scalp_horizons import comparison, execution_metrics, fit


def row(bid=.40, ask=.41, size=5, btc=100000):
    return dict(ub=bid, ua=ask, ubs=size, uas=size, db=1-ask, da=1-bid, dbs=size, das=size, ref=btc)


def test_restart_duplicate_clock_and_finite_market_bounds(tmp_path):
    path = tmp_path / "shadow.sqlite3"
    market = {"ticker": "BTC", "opens": 1000, "closes": 1900}
    log = HorizonJournal(path)
    assert log.observe(market, 1020, 1021, row()) is None
    assert log.observe(market, 1020, 1015, row()) is None
    assert log.observe(market, 1020, 1020, row())["primary_call"] == "WAIT"
    log.db.close()
    log = HorizonJournal(path)
    assert log.observe(market, 1021, 1020, row(.43, .44)) is None
    view = log.observe(market, 1599, 1598, row())
    assert view["contracts"]["UP"]["forecasts"][300]["future_bid"] is None
    view = log.observe(market, 1600, 1600, row())
    assert "market close" in view["contracts"]["DOWN"]["forecasts"][300]["reason"]
    assert log.observe(market, 1900, 1899, row()) is None
    assert log.db.execute("select receipt,ub from horizon_quote order by receipt").fetchall() == [
        (1020, .4), (1598, .4), (1600, .4)]
    assert log.db.execute("select count(*) from horizon_decision").fetchone() == (3,)
    for sql in ("UPDATE horizon_decision SET up='DOWN'", "DELETE FROM horizon_decision",
                "INSERT OR REPLACE INTO horizon_decision SELECT * FROM horizon_decision"):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            log.db.execute(sql)
        log.db.rollback()
    assert log.db.execute("select count(*) from horizon_decision").fetchone() == (3,)


def test_distinguishes_momentum_no_change_missing_and_expiration(tmp_path):
    log = HorizonJournal(tmp_path / "shadow.sqlite3")
    market = {"ticker": "BTC", "opens": 1000, "closes": 1900}
    for t in range(1000, 1900, 2):
        bid = .40 if t < 1030 else .45 if t < 1150 else .55
        log.observe(market, t, t, row(bid, bid + .01))
    assert not list(samples(log.db, 1000, 1899))
    data = [r for r in samples(log.db, 1000, 1900, execution=False) if r[2] == 120]
    assert all(r[2] == 120 for r in data)
    assert data[2][3] == data[2][-1]["actual"] == "UP"
    assert data[3][3] == data[3][-1]["actual"] == "DOWN"
    score = scoreboard(log.db, 1000, 1900)
    assert score[120]["correct"] >= 2
    assert score[300]["eligible"] < score[120]["eligible"]
    assert score[120]["flat"] and score[120]["wait"]


def fixture_quotes(last=124):
    q = []
    for t in range(0, last + 1, 2):
        bid = .55 if 30 <= t <= 32 else .40
        q.append(Quote(t, (bid, .41, 5, 5), (.40, .41, 5, 5)))
    return q, [r.ts for r in q]


def test_temporary_bid_touch_does_not_imply_filled_profit():
    quotes, times = fixture_quotes()
    result = labels(quotes, times, 0, 0, 200, "UP", 120, 1)
    assert result["actual"] == "FLAT"
    assert all(p["filled"] and p["exit"] == "TARGET" and not p["target"] for p in result["paths"].values())
    assert result["paths"][5]["net"] == pytest.approx(-.05)
    assert labels(quotes, times, 0, 0, 120, "UP", 120) is None


def test_insufficient_size_and_missing_quotes_are_distinct():
    quotes, times = fixture_quotes()
    quotes[2] = Quote(4, (.40, .41, 5, .25), (.40, .41, 5, 5))
    quotes[40:44], times[40:44] = [], []
    result = labels(quotes, times, 0, 0, 200, "UP", 120)
    assert result["paths"][3] == {"filled": False}
    assert result["paths"][5] == {"filled": True, "exit": "UNVERIFIED"}
    metrics = execution_metrics(list(result["paths"].values()))
    assert metrics["missed_entries"] == 1 and metrics["unverified_exits"] == 3
    assert metrics["net_per_signal"] is None


def test_chronological_scoring_and_model_reports():
    p = {"actual": "UP", "bid": .42, "paths": {d: {"filled": True, "net": .05, "target": True} for d in (3, 5, 10, 15)}}
    item = ("trained", "UP", 120, "UP", (.4,.41,5,5), "UP", p)
    models = {n: fit(n, [(str(i % 10), *item[1:]) for i in range(40)]) for n in ("Market base rate", "Book", "Book plus momentum", "Book momentum and BTC")}
    unseen = ("untouched", *item[1:-1], dict(p, actual="DOWN"))
    r = comparison([unseen], models)[120]
    assert r["Book"]["matched"] == 1
    assert r["Book"]["thresholds"][.9]["wrong"] == 1
    assert r["Book"]["execution"][3]["net_per_signal"] == .05
    assert r["no_change"]["flat_prediction"] == 1
    assert r["Book"]["brier_multiclass"] > 1
    no_fixed_bid = ("missing", *item[1:-1], dict(p, actual=None, bid=None))
    r = comparison([unseen, no_fixed_bid], models)[120]["Book"]
    assert r["matched"] == r["matched_unverifiable_direction"] == 1
    assert r["positive_net_research_signals"] == r["execution"][3]["signals"] == 2


def test_btc_source_must_precede_observation(tmp_path):
    log = HorizonJournal(tmp_path / "shadow.sqlite3")
    market = {"ticker": "BTC", "opens": 1000, "closes": 1900}
    log.observe(market, 1002, 1000, row(), btc_ts=999)
    log.observe(market, 1032, 1030, row(btc=100001), btc_ts=1031)
    assert btc_momentum(log.quotes, log.times, 1) is None
    log.observe(market, 1033, 1032, row(btc=100001), btc_ts=1031)
    assert btc_momentum(log.quotes, log.times, 2) == "UP"


def test_bid_direction_does_not_require_an_entry_ask_or_fill():
    quotes, times = fixture_quotes()
    quotes[0] = Quote(0, (.40, None, 5, None), (.40, .41, 5, 5))
    out = labels(quotes, times, 0, 0, 200, "UP", 120)
    assert out["actual"] == "FLAT"
    assert all(p["filled"] is None for p in out["paths"].values())
    quotes[0] = Quote(0, (.40, .41, 5, 5), (.40, .41, 5, 5))
    out = labels(quotes[:10], times[:10], 0, 0, 200, "UP", 120)
    assert out["actual"] is None and out["paths"][3]["filled"] is True
    assert out["paths"][3]["exit"] == "UNVERIFIED"


def test_display_uses_persisted_decision_until_next_slot(tmp_path):
    dbpath = tmp_path / "shadow.sqlite3"
    log = HorizonJournal(dbpath)
    market = {"ticker": "BTC", "opens": 1000, "closes": 1900}
    log.observe(market, 1000, 1000, row())
    a = log.observe(market, 1030, 1030, row(.44,.45))
    log.db.close()
    log = HorizonJournal(dbpath)
    b = log.observe(market, 1032, 1032, row(.38,.39))
    assert a["prediction_at"] == b["prediction_at"] == 1030
    assert a["contracts"]["UP"]["forecasts"] == b["contracts"]["UP"]["forecasts"]
    assert b["contracts"]["UP"]["bid"] == .38
    assert b["contracts"]["UP"]["forecasts"][120]["bid_direction"] == "RISE"
    assert b["contracts"]["UP"]["forecasts"][120]["prediction_expires_at"] == 1060
    log.observe(market, 1062, 1062, row(.37,.38))
    scores = scoreboard(log.db, 1000, 1900)
    for score in scores.values():
        assert sum(score[k] for k in ("correct", "wrong", "wait", "flat", "invalid")) == score["eligible"]
