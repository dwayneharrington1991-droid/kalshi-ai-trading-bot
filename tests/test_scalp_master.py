"""Master decision layer shadow recorder: 30 s grid, independent engine outputs, agreement, bounded, no decisions."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import scalp_master as sm  # noqa: E402

OPEN = 1_800_000_000.0
MKT = {"ticker": "KXBTC15M-T", "opens": OPEN, "closes": OPEN + 900}
ROW = {"ub": .40, "ua": .42, "db": .57, "da": .59}
INTEL = {"venues": {"coinbase": {"status": "LIVE", "executed": {"60s": {"one_sided": .6}}},
                    "kraken": {"status": "LIVE", "executed": {"60s": {"one_sided": .2}}}}}


def test_agreement_measures():
    a = sm.agreement({"x": .7, "y": .6, "z": None})
    assert a["n"] == 2 and a["unanimous"] and a["up_votes"] == 2 and a["disagreement"] > 0
    b = sm.agreement({"x": .7, "y": .3})
    assert not b["unanimous"] and abs(b["mean_logit"]) < 1e-9
    assert sm.agreement({})["n"] == 0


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
