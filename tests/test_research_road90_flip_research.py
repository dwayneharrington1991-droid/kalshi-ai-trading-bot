"""FLIP research candidate (90201): candidates, abstention, bands, prospective-only recording, retro refusal."""
import pytest
import research_road90_flip_research as FR
import research_road90_ledger as LG


def test_rise_without_opposite_confirmation_is_a_candidate_away_from_the_rising_side():
    r = FR.FlipRule()
    r.update("KX-1", 0.0, 0.30, 0.70)
    c = r.update("KX-1", 5.0, 0.32, 0.70)      # YES ask 30 -> 32 (+2c); NO ask unchanged
    assert c["abstain"] is False and c["away_from"] == "yes" and c["band"] == "10c+"


def test_missing_history_abstains_and_no_candidate_is_none():
    r = FR.FlipRule()
    assert r.update("KX-2", 0.0, 0.02, 0.98)["abstain"] is True
    r.update("KX-2", 1.0, 0.02, 0.98)
    assert r.update("KX-2", 5.5, 0.02, 0.98) is None       # no movement: no forced call


def test_bands_cover_the_requested_cent_ranges():
    assert FR.band_of(0.3) == "0.1-0.5c" and FR.band_of(0.7) == "0.5-1c"
    assert FR.band_of(2.0) == "1-3c" and FR.band_of(4.0) == "3-5c" and FR.band_of(7.0) == "5-10c"


def test_prospective_records_are_written_for_each_horizon_and_retro_is_refused(tmp_path):
    ledger = tmp_path / "prospective.jsonl"
    cand = {"away_from": "yes", "rise_c": 2.0, "opp_move_c": 0.0, "band": "10c+"}
    recs = FR.record_candidate(ledger, "KX-1", 100.0, cand, now=100.5)
    assert [r["horizon_s"] for r in recs] == [10, 15, 20]
    assert all(r["sha256"] and r["model_id"] == "flip_rule_v0" for r in recs)
    with pytest.raises(LG.LedgerRefused):
        FR.record_candidate(ledger, "KX-1", 100.0, cand, now=500.0)   # recorded long after the decision
    ok, problems = LG.verify(ledger)
    assert ok, problems
