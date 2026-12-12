"""Engine registry A–K tests (R90-208): every letter has one explicit status; no silent absence."""
import pytest
import research_road90_engines as R
import research_road90_engine_interface as I


def test_every_letter_a_to_k_has_a_status():
    assert set(R.STATUS) == set("ABCDEFGHIJK")


def test_registered_modules_import():
    results = R.check_modules()
    failed = {k: v for k, v in results.items() if v != "ok"}
    assert failed == {}, failed


def test_engine_j_is_an_emitter_class_and_abstains_until_fitted():
    import research_road90_engine_j_pipeline as J
    assert R.status("J") == "EMITTER_CLASS"
    assert "unfitted" in J.ENGINE_VERSION


def test_not_implemented_helper_still_abstains_explicitly():
    o = R.abstain_not_implemented("J", "KXBTC15M-T", "yes", 100.0, 100.0)
    assert o.abstain is True and o.probability is None
    assert o.abstain_reason == "engine_not_implemented"


def test_training_only_engine_is_never_an_emitter():
    assert R.status("C") == "TRAINING_ONLY"


def test_unknown_letter_is_refused():
    with pytest.raises(I.InterfaceError):
        R.status("Z")
