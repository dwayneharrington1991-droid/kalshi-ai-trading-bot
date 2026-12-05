import gzip
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_scalp_execution_audit as audit


def quote(t, bid=.39, ask=.4, age=0, size=1):
    return {"t": t, "quote_age": age, "ub": bid, "ua": ask, "ubs": size, "uas": size,
            "db": 1 - ask, "da": 1 - bid, "dbs": size, "das": size}


def market(rows):
    return {"ticker": "KXBTC15M-X", "fee_multiplier": 1, "rows": rows}


MODEL = {"left_bands": [[315, 450], [450, 600], [600, 900]],
         "table": {"40|2": {"offset_c": 10}, "60|2": {"offset_c": 10}}}


def test_delay_uses_frozen_decision_target_and_one_position_across_sides():
    rows = [quote(30), quote(35, .38, .39, age=2), quote(36, .38, .39),
            quote(40), quote(50, .53, .54), quote(55, .41, .42)]
    counters, trades = audit.replay(market(rows), MODEL, 5, "target_table")
    (trade,) = trades
    assert trade["side"] == "UP"
    assert trade["filled_at"] == 36 and trade["paid"] == .39 and trade["target"] == .50
    assert counters["overlap_prevented"] > 0
    assert trade["trigger_at"] == 50 and trade["exit_at"] == 55 and trade["reason"] == "TARGET"
    assert trade["target_executed"] is False
    assert trade["gross"] == pytest.approx(.02)
    assert trade["fees"] == pytest.approx(.04) and trade["net"] == -.02


def test_reversal_stop_and_fixed_window_use_only_executable_post_delay_prices():
    rows = [quote(30), quote(35), quote(40, .45, .46), quote(55, .35, .36),
            quote(60, .34, .35), quote(65, .25, .26, size=.5), quote(66, .25, .26),
            quote(71, .24, .25), quote(335, .44, .45)]
    times = [r["t"] for r in rows]
    fixed = audit.execute_exit(rows, times, "UP", 35, .40, .50, 330, 1, 5, "fixed_time")
    reversal = audit.execute_exit(rows, times, "UP", 35, .40, .50, 330, 1, 5, "target_with_reversal")
    stop = audit.execute_exit(rows, times, "UP", 35, .40, .50, 330, 1, 5, "target_with_stop")
    assert (fixed["trigger_at"], fixed["exit_at"]) == (330, 335)
    assert (reversal["reason"], reversal["trigger_at"], reversal["exit_at"]) == ("REVERSAL", 55, 60)
    assert (stop["reason"], stop["trigger_at"], stop["exit_at"]) == ("STOP", 60, 66)


def test_missing_exit_sets_bounds_without_inventing_profit_or_free_slot():
    rows = [quote(30), quote(35), quote(60), quote(65), quote(350), quote(355)]
    counted, trades = audit.replay(market(rows), MODEL, 5, "target_table")
    assert len(trades) == 1 and trades[0]["exit_at"] == 900 and trades[0]["net"] is None
    assert counted["signals"] == 1 and counted["overlap_prevented"] > 1
    report = audit.summarize([("X", (counted, trades))])
    assert report["net_per_signal"] is None
    assert report["net_per_signal_bounds"] == pytest.approx([-.42, .58])
    assert report["unresolved_exits"] == 1
    alternatives = audit.evaluate([market(rows)], MODEL, 5)
    assert alternatives["target_table"]["all_market_net_delta_per_market_bounds"] == [0, 0]
    assert alternatives["fixed_time"]["all_market_net_delta_per_market_bounds"] == [-1, 1]


def test_deterioration_requires_continuous_distinct_receipts_and_post_delay_bid():
    rows = [quote(40, .46, .47), quote(45, .35, .36), quote(50, .35, .36, age=5),
            quote(55, .34, .35), quote(60, .33, .34), quote(65, .31, .32)]
    trade = audit.execute_exit(rows, [r["t"] for r in rows], "UP", 35, .40, .50, 330, 1, 5,
                               "target_with_deterioration")
    assert (trade["reason"], trade["trigger_at"], trade["exit_at"]) == ("DETERIORATION", 60, 65)
    assert trade["bid"] == .31


def test_malformed_duplicate_or_missing_fee_evidence_refuses_replay():
    with pytest.raises(ValueError, match="duplicated timestamps"):
        audit.replay(market([quote(30), quote(30)]), MODEL, 5, "target_table")
    with pytest.raises(ValueError, match="unverified fees"):
        audit.replay(market([]) | {"fee_multiplier": None}, MODEL, 5, "target_table")


def test_read_only_cli_never_loads_protected_outcome_payload(tmp_path, monkeypatch, capsys):
    path = tmp_path / "export.gz"
    rows = [quote(30), quote(35), quote(80, .55, .56), quote(85, .53, .54)]
    cols = list(rows[0])
    payload = market(rows) | {"opens_at": audit.DEV_START, "cols": cols,
                              "rows": [[r[k] for k in cols] for r in rows]}
    with gzip.open(path, "wt") as f:
        f.write(json.dumps(payload, separators=(",", ":")) + "\n")
        f.write('{"opens_at":"' + audit.PROTECTED_START + '","outcome":INVALID}\n')
    before = path.read_bytes()
    monkeypatch.setattr(sys, "argv", ["audit", "--kalshi", str(path)])
    audit.main()
    result = json.loads(capsys.readouterr().out)
    assert result["independent_markets"] == 1
    assert set(result["delay_results"]) == {"3", "5", "10", "15"}
    assert path.read_bytes() == before


def test_exit_attribution_holds_the_entry_and_shares_the_same_unresolved_exposure():
    rows = [quote(30), quote(35), quote(55, .55, .56), quote(60, .53, .54), quote(335, .30, .31)]
    m = market(rows)
    outcomes = audit.evaluate([m], MODEL, 5)
    delta = outcomes["fixed_time"]["matched_entry_attribution"]
    assert delta["baseline_fills"] == delta["fully_resolved_markets"] == 1
    # The lower sell bid is 23 cents worse; the 30c exit fee is still two cents.
    assert delta["after_fee_delta_per_entry_bounds"] == pytest.approx([-.23, -.23])
    m = market(rows[:2])
    delta = audit.evaluate([m], MODEL, 5)["fixed_time"]["matched_entry_attribution"]
    assert delta["fully_resolved_markets"] == 0
    assert delta["after_fee_delta_per_entry_bounds"] == [0, 0]


@pytest.mark.parametrize("stamp", ["2026-12-02T00:00:00", "2026-12-02T00:01:00+00:00"])
def test_non_utc_aligned_or_naive_market_open_is_refused(stamp):
    with pytest.raises(ValueError, match="invalid market opening timestamp"):
        audit.opening_time({"ticker": "X", "opens_at": stamp})
