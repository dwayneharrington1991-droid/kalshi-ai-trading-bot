"""Engine I adapter on a REAL local cross-venue capture (read-only): receipts, freshness, lead-lag features."""
from pathlib import Path
import pytest
import research_road90_engine_i as IG

CAP = Path(__file__).resolve().parents[2] / "research_r3" / "fit" / "xvenue.sqlite3"
pytestmark = pytest.mark.skipif(not CAP.exists(), reason="local research capture not present")


@pytest.fixture(scope="module")
def venues():
    return IG.load(CAP)


def test_real_capture_has_three_venues_with_receipt_times(venues):
    assert set(venues) == {"binanceus", "bitstamp", "okx"}
    assert all(len(s["t"]) > 1000 for s in venues.values())


def test_features_use_only_rows_at_or_before_the_decision(venues):
    t = venues["okx"]["t"][5000] + 0.4
    f = IG.features(venues, t)
    for v, x in f.items():
        assert x["receipt_t"] <= t
        assert x["age_s"] >= 0


def test_real_decision_emits_valid_abstention_with_venue_receipts(venues):
    t = venues["okx"]["t"][5000] + 0.4
    out = IG.emit(venues, "KXBTC15M-TEST", "yes", decision_t=t, emitted_at=t + 0.1)
    assert out.abstain and out.abstain_reason == "no_registered_model" and out.probability is None
    assert out.engine_id == "I"
    assert all(k.startswith("venue_") for k in out.input_receipts)
    assert all(v <= t for v in out.input_receipts.values())


def test_stale_venues_abstain_as_no_fresh_venue(venues):
    t = venues["okx"]["t"][-1] + 3600.0
    out = IG.emit(venues, "KXBTC15M-TEST", "yes", decision_t=t, emitted_at=t + 0.1)
    assert out.abstain and out.abstain_reason == "no_fresh_venue"
