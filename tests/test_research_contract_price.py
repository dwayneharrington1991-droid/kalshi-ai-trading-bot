import gzip
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_contract_price as cp  # noqa: E402


def test_cross_exchange_loader_rejects_nonfinite_and_protected_observations(tmp_path):
    books = tmp_path / "books.csv.gz"
    cross = tmp_path / "cross.csv.gz"
    with gzip.open(books, "wt") as handle:
        handle.write("ts,venue,status,mid,imb_010\n"
                     "2,coinbase,LIVE,100,-.2\n"
                     "3,coinbase,LIVE,0,inf\n"
                     "nan,coinbase,LIVE,110,.4\n"
                     "5,coinbase,LIVE,120,.5\n")
    with gzip.open(cross, "wt") as handle:
        handle.write("received_ts,product,price\n"
                     "2,BTC-USD,100\n3,BTC-USD,nan\n4,BTC-USD,-1\n"
                     "-inf,BTC-USD,110\n5,BTC-USD,120\n")
    series = cp.load_pre_cutoff([books], "books", 5)
    assert series[("coinbase", "mid")].t == [2]
    assert series[("coinbase", "imb_010")].v == [-.2]
    assert cp.load_pre_cutoff([cross], "cross", 5)["BTC-USD"].v == [100]


def quote(t, bid, ask, size=5, age=0):
    return {"t": t, "quote_age": age, "ub": bid, "ua": ask, "ubs": size, "uas": size,
            "db": round(1 - ask, 4), "da": round(1 - bid, 4), "dbs": size, "das": size}


def test_execution_uses_delayed_executable_entry_and_measures_net_path():
    rows = [quote(30, .40, .43), quote(35, .41, .42), quote(45, .45, .47),
            quote(65, .50, .52), quote(70, .49, .51)]

    result = cp.execution_outcome(rows, [r["t"] for r in rows], 1, 1, 30, "UP", 30, 5)

    assert result["filled"] is True
    assert result["entry"] == .42
    assert result["future_bid"] == .49
    assert result["future_observed"] is True
    assert result["mfe"] > 0 and result["mae"] < result["mfe"]
    assert result["target_hits"]["0.03"] is True
    assert result["time_to_3c"] == 35
    assert result["net_reason"] == "executable_bid"
    assert result["adaptive_exits"]["0.05"]["net"] == pytest.approx(result["net"])


def test_missed_entry_is_zero_net_and_never_a_profitable_target_hit():
    rows = [quote(30, .40, .43), quote(35, .45, .47), quote(65, .50, .52)]

    result = cp.execution_outcome(rows, [r["t"] for r in rows], 1, 1, 30, "UP", 30, 5)

    assert result["filled"] is False
    assert result["net"] == 0
    assert result["net_reason"] == "missed_entry_zero"
    assert not any(result["target_hits"].values())


def test_contract_price_labels_require_new_entry_and_exit_quotes_and_executed_target():
    rows = [quote(30, .40, .43), quote(35, .39, .40, age=2), quote(36, .41, .42),
            quote(50, .50, .51), quote(55, .50, .51, age=1), quote(56, .44, .45),
            quote(71, .50, .51, age=1), quote(72, .46, .47)]
    result = cp.execution_outcome(rows, [r["t"] for r in rows], None, 1, 30, "UP", 30, 5)

    assert result["entry_time"] == 36 and result["entry"] == .42
    assert result["future_bid"] == .46
    assert result["target_hits"]["0.03"] is False and result["time_to_3c"] is None
    assert result["adaptive_exits"]["0.03"]["net"] == pytest.approx(-.02)


def test_contract_price_sampler_refuses_to_guess_missing_fees(monkeypatch):
    market = {"ticker": "TEST", "opens_at": cp.TRAIN_START, "rows": [quote(t, .40, .41) for t in range(100)]}
    monkeypatch.setattr(cp, "markets", lambda *args: iter([market]))
    with pytest.raises(ValueError, match="unverified fees"):
        cp.make_samples([], {}, {})


def test_anchored_bid_quantiles_fit_only_development_changes():
    def row(tk, bid, future):
        x = [0.] * (2 * len(cp.INPUTS))
        x[cp.INPUTS.index("decision_bid")] = bid
        x[cp.INPUTS.index("decision_ask")] = bid + .01
        return {"x": x, "future_bid": future, "ticker": tk}

    train = [row("A", .40, .38), row("B", .40, .43), row("C", .40, .50)]
    test = [row("D", .55, .01)]
    forecast = cp.anchored_bid_forecast(train, test, stratified=True)
    assert forecast[0, 1] == pytest.approx(.58)
    altered = [dict(test[0], future_bid=.99)]
    assert cp.anchored_bid_forecast(train, altered, stratified=True) == pytest.approx(forecast)


def test_missing_horizon_exit_uses_later_quote_or_conservative_unknown_loss():
    rows = [quote(30, .40, .43), quote(35, .41, .42), quote(80, .44, .46)]
    times = [r["t"] for r in rows]

    result = cp.execution_outcome(rows, times, None, 1, 30, "UP", 30, 5)

    assert result["future_observed"] is False
    assert result["net_reason"] == "later_bid"
    assert result["net"] == pytest.approx(cp.sc.exit_net(.44, .42, 1))

    unresolved = cp.execution_outcome(rows[:2], times[:2], None, 1, 30, "UP", 30, 5)
    assert unresolved["unresolved_exit"] is True
    assert unresolved["net"] < 0


def test_quantile_model_fits_training_slice_only_and_returns_finite_forecasts():
    rng = np.random.default_rng(2)
    X = rng.normal(size=(300, 4))
    y = 0.4 + 0.03 * X[:, 0] + rng.normal(0, .01, len(X))
    model = cp.fit_quantile(X, y, .5, epochs=20, batch_size=64)

    pred = model(X[:10])

    assert pred.shape == (10,)
    assert np.isfinite(pred).all()
    assert float(np.mean(np.abs(pred - y[:10]))) < .2


def test_cluster_summary_keeps_missed_entries_and_unresolved_losses_in_denominator():
    rows = [
        {"ticker": "market-a", "net": -.12, "filled": True, "net_reason": "full_loss",
         "future_observed": False, "path_observed": False, "unresolved_exit": True,
         "mfe": -.12, "mae": -.12},
        {"ticker": "market-a", "net": 0.0, "filled": False, "net_reason": "missed_entry_zero",
         "future_observed": False, "path_observed": False, "unresolved_exit": False,
         "mfe": None, "mae": None},
    ]

    summary = cp.cluster_summary(rows)

    assert summary["opportunities"] == 2
    assert summary["fills"] == 1 and summary["missed_entries"] == 1
    assert summary["profitable_opportunities_pct"] == 0
    assert summary["net_per_opportunity_after_fees"] == -.06
    assert summary["unresolved_exit_count"] == 1
    assert summary["max_drawdown_by_market_order_non_portfolio"] == .12


def test_evaluator_trains_calibrates_and_scores_strictly_chronological_partitions(monkeypatch):
    monkeypatch.setattr(cp, "HORIZONS", (30,))
    monkeypatch.setattr(cp, "DELAYS", (5,))
    monkeypatch.setattr(cp, "QUANTILES", (.5,))
    original_fit = cp.fit_quantile
    monkeypatch.setattr(cp, "fit_quantile", lambda X, y, q, seed=13: original_fit(
        X, y, q, epochs=5, batch_size=64, seed=seed
    ))
    records = []
    partitions = (
        ("2026-12-01T04:00:00+00:00", "train"),
        ("2026-12-01T19:00:00+00:00", "calibration"),
        ("2026-12-02T01:00:00+00:00", "test"),
    )
    for start, part in partitions:
        opened = cp.epoch(start)
        for i in range(40):
            positive = i % 2 == 0
            features = {key: None for key in cp.INPUTS}
            features.update(decision_bid=.40, decision_ask=.42, decision_spread=.02,
                            decision_mid=.41, seconds_left=800, horizon_s=30, delay_s=5)
            records.append({
                "ticker": f"{part}-{i // 2}", "opened": opened, "decision": float(i),
                "side": "UP" if i % 2 == 0 else "DOWN", "delay": 5, "horizon": 30,
                "fee_multiplier": 1.0, "x": cp.vector(features), "filled": True,
                "entry": .42, "future_bid": .50 if positive else .35,
                "future_observed": True, "net": .04 if positive else -.10,
                "net_reason": "horizon_bid", "mfe": .04 if positive else -.01,
                "mae": -.01 if positive else -.10,
                "target_hits": {"0.01": positive, "0.03": positive, "0.05": positive},
                "time_to_3c": 15 if positive else None,
                "path_observed": True, "unresolved_exit": False,
            })
    train_edge = dict(records[0], ticker="train-edge",
                      opened=cp.epoch("2026-12-01T16:00:00+00:00") - 899)
    calibration_edge = dict(records[40], ticker="calibration-edge",
                            opened=cp.epoch("2026-12-02T00:00:00+00:00") - 899)
    records.extend((train_edge, calibration_edge))

    report = cp.evaluate(records)
    metrics = report["metrics"]["5s/30s"]

    assert report["status"] == "DEVELOPMENT_VALIDATION_ONLY"
    assert report["n_train"] == 40 and report["n_calibration"] == 40 and report["n_test"] == 40
    assert report["n_purged_train"] == report["n_purged_calibration"] == 1
    assert metrics["profit_probability"]["status"] == "CALIBRATED"
    assert metrics["target_3c_probability"]["status"] == "CALIBRATED"
    assert metrics["regression"]["future_executable_bid"]["n_test"] == 40
    assert "mean_forecast_net" in metrics["median_forecast_net_after_fees"]
    assert "target_3c_then_max_hold" in metrics["adaptive_exit_comparison"]
