"""Order-flow Telegram context: labelled, never a prediction, UNAVAILABLE when stale."""
import json
import time

from src.signals_display import orderflow_context as oc


def _venue(buy, sell, coverage="COMPLETE", status="LIVE", window="60s", trades=10):
    return {"status": status, "pressure": {"label": "MIXED"}, "bands": {}, "walls": [],
            "trades": {window: {"buy_btc": buy, "sell_btc": sell, "trades": trades, "large_trades": 0,
                                "coverage": coverage, "covered_s": 60.0}}}


def _data(cb=(0.5, 0.2), kr=(0.215, 1.26), cb_cov="COMPLETE", kr_cov="COMPLETE", age=0.5):
    return {"generated_at": time.time() - age,
            "venues": {"coinbase": _venue(*cb, coverage=cb_cov), "kraken": _venue(*kr, coverage=kr_cov)}}


def test_combined_line_sums_both_complete_venues():
    assert oc.line(_data()) == ("ORDER FLOW (60s, Coinbase+Kraken; context, not a prediction): BUY 0.715 BTC | "
                                "SELL 1.460 BTC | NET −0.745 BTC | SELL PRESSURE (sellers more aggressive)")


def test_labels_follow_the_stated_imbalance_rule():
    assert "BUY PRESSURE (buyers more aggressive)" in oc.line(_data(cb=(1.2, 0.8), kr=(0.0, 0.0)))   # +0.2 exactly
    assert "MIXED (neither side dominant)" in oc.line(_data(cb=(1.1, 0.9), kr=(0.0, 0.0)))
    assert "SELL PRESSURE" in oc.line(_data(cb=(0.8, 1.2), kr=(0.0, 0.0)))
    quiet = oc.line(_data(cb=(0.0, 0.0), kr=(0.0, 0.0)))     # verified complete coverage: a real zero
    assert "BUY 0.000 BTC | SELL 0.000 BTC | NET +0.000 BTC | QUIET (no trades)" in quiet


def test_incomplete_venue_is_partial_never_zero():
    line = oc.line(_data(kr_cov="PARTIAL"))
    assert "(60s, Coinbase;" in line and "BUY 0.500 BTC | SELL 0.200 BTC" in line
    assert line.endswith("| PARTIAL: Kraken unavailable")
    assert "UNAVAILABLE — trade feeds incomplete" in oc.line(_data(cb_cov="UNAVAILABLE", kr_cov="PARTIAL"))
    old_collector = _data(); [t["trades"]["60s"].pop("coverage") for t in old_collector["venues"].values()]
    assert "UNAVAILABLE" in oc.line(old_collector)            # no coverage report -> never shown as complete
    assert oc.line(None) == "ORDER FLOW (60s; context, not a prediction): UNAVAILABLE — collector data stale or missing"


def test_volume_rejects_bad_numbers_and_reports_percentages():
    v = oc.volume(_data(cb=(3.0, 1.0), kr=(float("nan"), 1.0)))
    assert v["status"] == "PARTIAL" and v["venues"] == ["Coinbase"] and v["buy_pct"] == 75.0 and v["net_btc"] == 2.0


def test_stale_snapshot_is_not_loaded(tmp_path):
    f = tmp_path / "ob.json"
    f.write_text(json.dumps(_data(age=30)))
    assert oc.load(f) is None                                            # stale snapshot is never used
    f.write_text(json.dumps(_data(age=1)))
    assert oc.load(f) is not None


def test_messages_carry_the_context_line_without_changing_the_five_lines(tmp_path, monkeypatch):
    import importlib.util
    from datetime import datetime, timezone
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("d", root / "scripts" / "dual_ai_alerts.py")
    d = importlib.util.module_from_spec(spec); spec.loader.exec_module(d)
    monkeypatch.setattr(oc, "LATEST", tmp_path / "missing.json")
    monkeypatch.setattr(oc.load, "__defaults__", (tmp_path / "missing.json", None))
    t = datetime(2026, 11, 27, 3, 0, 2, tzinfo=timezone.utc)
    msg = d.message("READY", {"ticker": "KX", "opens": t, "closes": t, "generated": t, "live": "UP", "live_up": 0.6,
                              "challenger": "WAIT", "challenger_up": 0.52, "combined": "WAIT", "combined_up": 0.56})
    lines = msg.split("\n")
    assert lines[1].startswith("COMBINED CALL:") and lines[5].startswith("MINUTE-6 FINAL:")
    assert lines[6] == "ORDER FLOW (60s; context, not a prediction): UNAVAILABLE — collector data stale or missing"


def test_first6_lock_ignores_candles_at_or_after_the_open():
    """Leakage guard for the FIRST 6 MIN shadow model: candles starting at/after the open never reach predict()."""
    from src.signals_display import first6
    opens = 1_795_900_500 - (1_795_900_500 % 900)
    candles = [(opens - 60 * i, 1, 1, 1, 60000 + (i % 7)) for i in range(70, 0, -1)]
    base = first6.closes_to_open(candles, opens)
    later = candles + [(opens + 60 * i, 1, 1, 1, 10.0 * (i + 1)) for i in range(0, 8)]
    assert first6.closes_to_open(later, opens) == base and len(base) == 65
    assert first6.predict(first6.closes_to_open(later, opens)) == first6.predict(base)
