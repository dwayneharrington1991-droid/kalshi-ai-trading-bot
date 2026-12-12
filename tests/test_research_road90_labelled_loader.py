"""Labelled-row loader tests (R90-190): synthetic fixtures only, causal labels, horizon matching, no guessed labels."""
import json
import research_road90_labelled_loader as L


def write_log(path, records):
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")


def eo(engine, p, t, horizon=15.0, abstain=False, ticker="KX-1", side="yes"):
    return {"engine_id": engine, "probability": None if abstain else p, "abstain": abstain, "decision_t": t,
            "horizon_s": horizon, "market_ticker": ticker, "side": side}


def test_contract_price_and_abstentions_are_skipped(tmp_path):
    log = tmp_path / "s.jsonl"
    write_log(log, [
        {"engine": "price:tirex", "output": {"kind": "CONTRACT_PRICE_FORECAST", "median": [0.5]}},
        {"engine": "neural", "output": [eo("C", None, 1.0, abstain=True)]},
        {"engine": "neural", "output": [eo("C", 0.4, 2.0)]},
    ])
    rows = L.load_probability_rows(log)
    assert [r["engine_id"] for r in rows] == ["C"] and rows[0]["probability"] == 0.4


def test_horizon_must_match_the_registered_label(tmp_path):
    log = tmp_path / "s.jsonl"
    write_log(log, [{"engine": "neural", "output": [eo("C", 0.4, 2.0, horizon=180.0)]}])
    assert L.load_probability_rows(log) == []


def test_label_uses_only_prices_after_decision_and_needs_full_window(tmp_path):
    series = {"KX-1": [(0.0, 0.40), (5.0, 0.43), (20.0, 0.44)]}
    rows = [{"t": 0.0, "engine_id": "C", "probability": 0.4, "market_ticker": "KX-1", "side": "yes", "horizon_s": 15.0}]
    out = L.attach_ask_rise_labels(rows, series)
    assert out[0]["label"] == 1            # 0.43 - 0.40 >= 0.02 at t=5 (inside 15 s)
    short = {"KX-1": [(0.0, 0.40), (5.0, 0.41)]}   # window not covered to t=15
    assert L.attach_ask_rise_labels(rows, short) == []


def test_no_onset_gives_label_zero(tmp_path):
    series = {"KX-1": [(0.0, 0.40), (10.0, 0.40), (16.0, 0.41)]}
    rows = [{"t": 0.0, "engine_id": "C", "probability": 0.4, "market_ticker": "KX-1", "side": "yes", "horizon_s": 15.0}]
    assert L.attach_ask_rise_labels(rows, series)[0]["label"] == 0


def test_down_row_is_labelled_from_the_no_side_series():
    # NO ask rises 0.40 -> 0.43 (YES bid falls from 0.60 to 0.57): onset inside 15 s for a DOWN contract
    yes_top = {"KX-1": {"no": [(0.0, 0.40), (5.0, 0.43), (20.0, 0.44)], "yes": []}}
    rows = [{"t": 0.0, "engine_id": "C", "probability": 0.4, "market_ticker": "KX-1", "side": "no", "horizon_s": 15.0}]
    assert L.attach_ask_rise_labels(rows, yes_top)[0]["label"] == 1


def test_yes_row_never_uses_the_no_series():
    rows = [{"t": 0.0, "engine_id": "C", "probability": 0.4, "market_ticker": "KX-1", "side": "yes", "horizon_s": 15.0}]
    assert L.attach_ask_rise_labels(rows, {"KX-1": {"no": [(0.0, 0.40), (5.0, 0.60)], "yes": []}}) == []
