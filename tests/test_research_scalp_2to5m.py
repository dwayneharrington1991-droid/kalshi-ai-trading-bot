"""Safety and scoring regression tests for the isolated 2–5-minute baseline."""
import gzip
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_scalp_2to5m as p


def market(ticker="KXBTC15M-TEST"):
    rows = []
    for t in range(0, 650, 2):
        b = round(.25 + t * .0002, 5)
        rows.append({"t": t, "quote_age": 0, "ub": b, "ua": b + .02,
                     "ubs": 4, "uas": 4,
                     "db": round(.73 - t * .0002, 5),
                     "da": round(.75 - t * .0002, 5),
                     "dbs": 4, "das": 4})
    return {"ticker": ticker, "rows": rows}


def test_future_rows_cannot_change_an_earlier_forecast():
    m = market()
    before = p.forecasts(m, 100, min_move=.001)
    for row in m["rows"]:
        if row["t"] > 100:
            row["ub"], row["ua"], row["db"], row["da"] = .03, .05, .93, .95
    assert p.forecasts(m, 100, min_move=.001) == before


def test_all_horizons_and_both_contracts():
    result = p.forecasts(market(), 100, min_move=.001)
    assert len(result) == 8
    assert {x["horizon_s"] for x in result} == set(p.HORIZONS)
    assert {x["side"] for x in result} == {"UP", "DOWN"}
    assert all(x["confidence"] is None for x in result)
    assert {x["direction"] for x in result if x["side"] == "UP"} == {"RISE"}
    assert {x["direction"] for x in result if x["side"] == "DOWN"} == {"FALL"}


def test_market_close_is_wait_not_fake_prediction():
    result = p.forecasts(market(), 800, min_move=.001)
    assert all(x["direction"] == "WAIT" for x in result)


def test_missing_quotes_are_unverifiable_not_wins():
    m = market()
    predictions = p.forecasts(m, 100, min_move=.001)
    m["rows"] = [r for r in m["rows"] if r["t"] <= 105]
    scores = p.score(predictions, m)
    assert all(x["outcome"] == "UNVERIFIABLE" for x in scores)


def test_stale_or_crossed_quotes_never_make_calls():
    m = market()
    for row in m["rows"]:
        row["quote_age"] = 12
    assert all(x["direction"] == "WAIT" for x in p.forecasts(m, 100, min_move=.001))
    m = market()
    for row in m["rows"]:
        row["ub"], row["ua"] = .7, .6
    assert all(x["direction"] == "WAIT" for x in p.forecasts(m, 100, min_move=.001) if x["side"] == "UP")


def test_score_only_at_horizon_and_count_flat_as_wrong():
    m = market()
    pred = p.forecasts(m, 100, min_move=.001)
    observed = p.score(pred, m)
    assert all(x["outcome"] == "CORRECT" for x in observed)
    for row in m["rows"]:
        if row["t"] >= 220:
            row["ub"] = .27
            row["ua"] = .29
    rescored = p.score(pred, m)
    assert any(x["outcome"] == "WRONG" for x in rescored if x["side"] == "UP")


def test_export_audit_preserves_denominators(tmp_path):
    m = market()
    cols = list(m["rows"][0])
    path = tmp_path / "sample.jsonl.gz"
    with gzip.open(path, "wt") as f:
        f.write(json.dumps({"ticker": m["ticker"], "cols": cols,
                            "rows": [[r[k] for k in cols] for r in m["rows"]]}) + "\n")
    report = p.audit(path)
    assert report["markets"] == 1
    assert report["validation"] == "RETROSPECTIVE_ONLY_NOT_FOR_TRADING"
    assert len(report["results"]) == 8
    for item in report["results"].values():
        assert item["correct"] + item["wrong"] + item["wait"] + item["unverifiable"] == 18
