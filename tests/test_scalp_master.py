"""Master decision layer shadow recorder: 30 s grid, independent engine outputs, agreement, bounded, no decisions."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import scalp_master as sm  # noqa: E402
import research_master as rm  # noqa: E402

OPEN = 1_800_000_000.0
MKT = {"ticker": "KXBTC15M-T", "opens": OPEN, "closes": OPEN + 900}
ROW = {"ub": .40, "ua": .42, "db": .57, "da": .59}
INTEL = {"venues": {"coinbase": {"status": "LIVE", "executed": {"60s": {"one_sided": .6, "covered_s": 60}}},
                    "kraken": {"status": "LIVE", "executed": {"60s": {"one_sided": .2, "covered_s": 60}}}}}


def test_agreement_measures():
    a = sm.agreement({"x": .7, "y": .6, "z": None})
    assert a["n"] == 2 and a["unanimous"] and a["up_votes"] == 2 and a["disagreement"] > 0
    b = sm.agreement({"x": .7, "y": .3})
    assert not b["unanimous"] and abs(b["mean_logit"]) < 1e-9
    assert sm.agreement({})["n"] == 0
    assert sm.agreement({"nan": float("nan"), "out_of_range": 1.1, "boolean": True})["n"] == 0


def test_records_once_per_grid_slot_with_signed_inputs(tmp_path):
    m = sm.MasterShadow(tmp_path / "m.jsonl")
    tox = {"status": "SCANNING", "p_bid_rise": {"UP": .6, "DOWN": .45}}
    chart = {"status": "DATA STALE", "p_bid_rise": {"UP": .9, "DOWN": .1}}     # stale engine -> not used
    assert m.record(OPEN + 10, MKT, ROW, True, tox, chart, {"UP": 6.0, "DOWN": -6.0}, INTEL) is None  # before first slot
    r = m.record(OPEN + 31, MKT, ROW, True, tox, chart, {"UP": 6.0, "DOWN": -6.0}, INTEL)
    assert m.record(OPEN + 45, MKT, ROW, True, tox, chart, {}, INTEL) is None  # same 30 s slot
    assert m.record(OPEN + 61, MKT, ROW, True, tox, chart, {}, INTEL) is not None
    up, dn = r["sides"]["UP"], r["sides"]["DOWN"]
    assert r["quote_fresh"] is True
    assert up["scores"]["chart2"] is None and up["scores"]["tox"] == .6
    assert up["flow60"] == .4 and dn["flow60"] == -.4 and abs(up["kalshi_mid"] - .41) < 1e-9
    assert up["agreement"]["up_votes"] == 3 and dn["agreement"]["down_votes"] == 3
    lines = (tmp_path / "m.jsonl").read_text().splitlines()
    assert len(lines) == 2 and json.loads(lines[0])["t"] == 31.0


def test_recording_stops_at_the_size_cap(tmp_path, monkeypatch):
    p = tmp_path / "m.jsonl"
    p.write_text("x" * 100)
    monkeypatch.setattr(sm, "MAX_BYTES", 50)
    m = sm.MasterShadow(p)
    assert m.record(OPEN + 31, MKT, ROW, True, {}, {}, {}, INTEL) is None and p.read_text() == "x" * 100


def test_adaptive_ensemble_uses_purged_train_calibration_and_later_test_slices():
    data = []
    for i in range(1200):
        up = i % 4 < 2
        tox = 0.75 if up else 0.25
        chart = 0.65 if up else 0.35
        scores = {"tox": tox, "chart2": chart, "mom": 0.60 if up else 0.40, "flow": 0.55 if up else 0.45}
        row = {"ts": float(i), "ticker": f"M{i // 30}"}
        agreement = sm.agreement(scores)
        data.append((row, "UP", "UP" if up else "DOWN", scores, agreement))

    train, calibration, test = rm.chronological_slices(data, horizon=120)
    result = rm.selective_stack(train, calibration, test)

    assert train and calibration and test
    assert max(d[0]["ts"] + 125 for d in train) < min(d[0]["ts"] for d in calibration)
    assert max(d[0]["ts"] + 125 for d in calibration) < min(d[0]["ts"] for d in test)
    assert result["status"] == "EVALUATED"
    assert result["selected_n"] > 0
    assert result["paired_test_markets"] >= 5
    assert result["coverage"] <= 1
    assert set(result["ablation"]) == {"all_engines", "without_tox", "without_chart2", "without_mom",
                                       "without_flow"}


def test_adaptive_ensemble_does_not_treat_one_available_engine_as_agreement():
    data = []
    for i in range(1200):
        up = i % 4 < 2
        scores = {"tox": 0.7 if up else 0.3, "chart2": None, "mom": None, "flow": None}
        row = {"ts": float(i), "ticker": f"M{i // 30}"}
        data.append((row, "UP", "UP" if up else "DOWN", scores, {"n": 1, "disagreement": 0.0}))
    train, calibration, test = rm.chronological_slices(data, horizon=120)

    result = rm.selective_stack(train, calibration, test)

    assert result["status"] == "INSUFFICIENT MULTI-ENGINE CALIBRATION"


def test_stale_quotes_are_not_recorded_as_market_inputs(tmp_path):
    m = sm.MasterShadow(tmp_path / "m.jsonl")
    r = m.record(OPEN + 31, MKT, ROW, False, {}, {}, {"UP": 6.0, "DOWN": -6.0}, INTEL)

    assert r["quote_fresh"] is False
    assert r["sides"]["UP"]["bid"] is None
    assert r["sides"]["UP"]["ask"] is None
    assert r["sides"]["UP"]["kalshi_mid"] is None
    assert r["sides"]["UP"]["mom_cents"] is None
    assert r["sides"]["UP"]["scores"]["mom"] is None
    assert r["sides"]["UP"]["flow60"] == .4


def test_partial_or_invalid_flow_coverage_is_not_a_master_vote(tmp_path):
    intel = {"venues": {
        "coinbase": {"status": "LIVE", "executed": {"60s": {"one_sided": .8, "covered_s": 29.9}}},
        "kraken": {"status": "LIVE", "executed": {"60s": {"one_sided": -.2, "covered_s": 30}}},
    }}
    master = sm.MasterShadow(tmp_path / "m.jsonl")
    row = master.record(OPEN + 31, MKT, ROW, True, {}, {}, {}, intel)

    assert row["sides"]["UP"]["flow60"] == -.2
    assert row["sides"]["UP"]["scores"]["flow"] == .4
    assert row["sides"]["DOWN"]["scores"]["flow"] == .6
    assert row["sides"]["UP"]["agreement"]["n"] == 1


def test_nonfinite_or_out_of_range_flow_is_not_a_master_vote(tmp_path):
    intel = {"venues": {
        "coinbase": {"status": "LIVE", "executed": {"60s": {"one_sided": float("nan"), "covered_s": 60}}},
        "kraken": {"status": "LIVE", "executed": {"60s": {"one_sided": 1.1, "covered_s": 60}}},
    }}
    master = sm.MasterShadow(tmp_path / "m.jsonl")
    row = master.record(OPEN + 31, MKT, ROW, True, {}, {}, {}, intel)

    assert row["sides"]["UP"]["flow60"] is None
    assert row["sides"]["UP"]["scores"]["flow"] is None
    assert row["sides"]["UP"]["agreement"]["n"] == 0


def test_provenance_fields_are_additive_and_exact(tmp_path):
    import scalp_opportunity as so
    m = sm.MasterShadow(tmp_path / "m.jsonl")
    row = {**ROW, "ubs": 12, "uas": 3, "dbs": 7, "das": 0, "quote_t": 30.4}
    tox = {"status": "SCANNING", "p_bid_rise": {"UP": .6, "DOWN": .45}}
    r = m.record(OPEN + 31, MKT, row, True, tox, {"status": "DATA STALE"}, {"UP": 6.0, "DOWN": -6.0}, INTEL)
    assert r["versions"]["tox"] == f"xex-tox:{so.MODEL_SHA}" and r["versions"]["chart2"] == f"xex-chart2:{so.CHART2_SHA}"
    assert r["versions"]["mom"].startswith("mom:") and r["versions"]["flow"].startswith("flow:")
    assert r["quote_received_at"] == OPEN + 30.4
    up = r["sides"]["UP"]
    assert (up["bid_size"], up["ask_size"]) == (12, 3) and up["engine_received_at"]["tox"] == OPEN + 31
    assert up["engine_received_at"]["chart2"] is None                         # stale engine: no receipt claimed
    for key in ("bid", "ask", "kalshi_mid", "scores", "agreement"):           # existing fields unchanged
        assert key in up
    stale = sm.MasterShadow(tmp_path / "n.jsonl").record(OPEN + 31, MKT, row, False, tox, {}, {}, INTEL)
    assert stale["quote_received_at"] is None and stale["sides"]["UP"]["bid_size"] is None
